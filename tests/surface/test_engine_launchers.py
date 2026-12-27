"""채팅 엔진의 Windows 띄우개 둘(`scripts/windows/serve-engine.ps1` 상주판 · `serve-engine-dev.ps1` 개발판)을 진짜 PowerShell 5.1 로 돌린다.

잰 것은 셋이다(#663 교차 검토 R1 의 P1 셋). 엔진 자식이 띄운 셸의 자격 · 세션 표지를 받지 않는가(가짜 엔진이 받은 환경의 **이름**을 적는다), `-Stop` · `-Start` 가
같은 빌드의 다른 엔진(홈이 다른)을 자기 것으로 보지 않는가, 경로의 **부모** 폴더가 라이브 설치본으로 가는 junction 이어도 거절하는가. 재검토가 더한 둘 -
설치본을 UNC(`\\\\localhost\\C$\\...`)나 UNC 로 풀리는 드라이브 경로로 불러도, 있는 홈 **안에** 설치본으로 가는 링크가 있어도 거절하는가.

격리: 띄우개는 이 체크아웃이 아니라 임시 `repo` 에 복사한 사본이다 - 그 `repo` 의 `.venv` 는 임시 venv 이고 `backend/cli.py` 는 setup 이 찍는 네 줄만 찍는 가짜라
진짜 setup · DB · 키링은 하나도 닿지 않는다. 포크도 가짜다(`bin.mjs` 는 받은 환경의 이름을 적고 끝나거나, 정해진 시험 포트에서 듣기만 한다). node 는 PATH 의 것이고
가짜 포크의 `engines.node` 를 그 판으로 적는다. 프로세스 환경은 허용 목록이라 이 기계의 토큰 · 자격은 넘어가지 않고, 시험이 넣는 자격 꼴의 이름은 값에 `synthetic` 이
든 가짜다. 가짜 엔진은 그 값을 적지 않는다(이름만). 사용자 프로필(`USERPROFILE`)도 이 기계의 것이 아니라 빈 임시 폴더다(`launcher_profile`). 포트는 시험마다
운영체제가 내준 빈 포트이고(고정 포트는 병렬 실행 · 같은 PC 의 다른 세션과 부딪친다) 상주 · 라이브 · 개발판 포트는 쓰지 않는다.

건너뛰기: 파일 전체가 Windows · PowerShell 5.1 · node.exe 가 없으면 건너뛰고, UNC 시험 셋은 관리 공유(`\\\\localhost\\C$`)가 닿지 않으면(관리자가 아닌
계정 · CI 러너에 흔하다), 심볼릭 링크 · 짧은 이름 · 읽을 수 없는 폴더 시험은 그 권한 · 볼륨이 없으면 건너뛴다. 그런 자리의 녹색은 이 막이들을 잰 것이 아니다 - `pytest -rs` 로
까닭을 보고, 막이를 고쳤으면 관리 공유가 닿는 Windows 에서 돌린다(`scripts/windows/README.md`).
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from _paths import REPO_ROOT

POWERSHELL = shutil.which("powershell.exe")
# Windows PowerShell 5.1 전용 시험이라(`test_grok_bot_guide_powershell.py` 와 같은 부류) CI 의 Linux frontend_tools 단계에는 들지 않는다 - node 도 Windows 의 node.exe 를 찾는다
NODE = shutil.which("node.exe")
pytestmark = pytest.mark.skipif(sys.platform != "win32" or POWERSHELL is None or NODE is None,
                                reason="Windows PowerShell 5.1 and node only")

SCRIPTS = REPO_ROOT / "scripts" / "windows"
CONTROL = "http://127.0.0.1:8062"   # 가짜 setup 이 그대로 되찍는 제어면 주소 - 아무도 부르지 않는다

# 셸이 기본으로 갖는 이름만 물려준다(값은 이 기계의 것 - 자격이 아니다). USERPROFILE 은 물려주지 않는다(base_env)
BASE_NAMES = ("SystemRoot", "SystemDrive", "windir", "ComSpec", "PATH", "PATHEXT", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA",
              "ProgramData", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "CommonProgramFiles", "CommonProgramW6432", "HOMEDRIVE",
              "HOMEPATH", "USERNAME", "USERDOMAIN", "OS", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "PSModulePath", "ALLUSERSPROFILE",
              "PUBLIC")

# 띄운 셸이 엔진에 넘기면 안 되는 이름 - 이 PC 의 에이전트 세션(CLAUDE_ · ANTHROPIC_) · Orca 창(ORCA_) 표지와 자격, 흔한 자격 꼴(_TOKEN · _KEY · _SECRET ·
# _PASSWORD · _CREDENTIALS), Nabla · 라이브 설치본의 이름, 디버거 설정. 값은 모두 가짜다
CREDENTIALS = {
    "CLAUDE_CODE_MESSAGING_TOKEN": "synthetic-messaging", "CLAUDE_CODE_SESSION_ID": "synthetic-session",
    "CLAUDE_CODE_OAUTH_TOKEN": "synthetic-oauth", "CLAUDECODE": "1", "AI_AGENT": "synthetic-agent",
    "ANTHROPIC_AUTH_TOKEN": "synthetic-auth", "ANTHROPIC_BASE_URL": "http://127.0.0.1:1/synthetic",
    "ORCA_AGENT_LAUNCH_TOKEN": "synthetic-launch", "ORCA_AGENT_HOOK_TOKEN": "synthetic-hook", "ORCA_PANE_KEY": "synthetic-pane",
    "GITHUB_TOKEN": "synthetic-gh", "SYNTHETIC_SERVICE_SECRET": "synthetic", "SYNTHETIC_DB_PASSWORD": "synthetic",
    "SYNTHETIC_SIGNING_KEY": "synthetic", "OPENAI_API_KEY": "synthetic-openai", "GOOGLE_APPLICATION_CREDENTIALS": "C:\\synthetic\\gcp.json",
    "NABLA_VAULT": "C:\\synthetic\\vault", "T3CODE_HOME": "C:\\synthetic\\t3", "NABLAENGINE_HOME": "C:\\synthetic\\nablaengine", "ELECTRON_RUN_AS_NODE": "1",
    # node 가 받아들이는 값이다 - `--inspect=127.0.0.1:1` 처럼 node 를 깨는 값이면 새어 나가도 node 판 조회 · 가짜 엔진이 먼저 실패해 아래 이름 맞대기 대신
    # 엉뚱한 자리(종료 코드 · 없는 child-env.json)에서 끝나 무엇이 샜는지 가린다(감사 B/P3). 빼는 까닭(`--inspect`)은 이름에 있지 이 값에 있지 않다
    "NODE_OPTIONS": "--no-deprecation",
    "VITE_WS_URL": "ws://127.0.0.1:1", "PWD": "C:\\synthetic\\pwd",
    # 밑줄 없는 꼴 · 도구마다의 이름 · 사용자 정보를 실은 주소(감사 B/P3)
    "PGPASSWORD": "synthetic", "MYSQL_PWD": "synthetic", "GITHUB_PAT": "synthetic-pat", "npm_config__authToken": "synthetic-npm",
    "BW_SESSION": "synthetic-bw", "OP_SESSION_synthetic": "synthetic-op", "SSH_AUTH_SOCK": "C:\\synthetic\\agent.sock",
    "DATABASE_URL": "postgresql://127.0.0.1/synthetic", "SYNTHETIC_CACHE_URL": "redis://:synthetic@127.0.0.1:1/0",
    # 재검토가 더한 꼴 - DSN 의 열쇠, 연결 문자열, gpg-agent 소켓, 레지스트리 자격, `git -c` 의 bearer 머리(띄우개의 git 도 읽으므로 git 이 받아들이는 꼴이다),
    # 따옴표로 감싼 사용자 정보 주소
    "SENTRY_DSN": "https://synthetic@127.0.0.1:1/1", "AZURE_STORAGE_CONNECTION_STRING": "AccountName=synthetic;AccountKey=synthetic",
    "GPG_AGENT_INFO": "C:\\synthetic\\gpg.sock", "DOCKER_AUTH_CONFIG": '{"auths":{"synthetic":{}}}',
    "GIT_CONFIG_PARAMETERS": "'http.extraheader'='Authorization: Bearer synthetic'", "SYNTHETIC_QUOTED_URL": '"postgres://synthetic:synthetic@127.0.0.1/db"',
    # 번호 붙은 Git 실행 중 설정 - 같은 bearer 머리의 다른 꼴(R6-A A3)
    "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader", "GIT_CONFIG_VALUE_0": "Authorization: Bearer synthetic-git-header",
}
# 자격이 아닌 사람의 설정은 그대로 간다 - claude 가 Git Bash 와 기본 계정의 폴더를 찾는 설정은 CLAUDE_ 로 시작해도 둔다
KEPT = {"SYNTHETIC_PLAIN_SETTING": "synthetic-kept", "HTTPS_PROXY": "http://127.0.0.1:1", "CLAUDE_CODE_GIT_BASH_PATH": "C:\\synthetic\\bash.exe",
        "CLAUDE_CONFIG_DIR": "C:\\synthetic\\claude",
        "SYNTHETIC_PLAIN_URL": "http://127.0.0.1:1/synthetic",
        # 프록시는 사용자 정보를 실었어도 둔다 - 엔진이 바깥에 닿는 길이다(D659 2 「환경」의 한계)
        "ALL_PROXY": "http://synthetic:synthetic@127.0.0.1:1"}

# 짝짓기 자격을 찍던 옛 serve 의 줄(포크 계약 6 전) - 토큰 값과 그 주소 · 앱 링크 · QR, 그리고 가리지 않아야 할 평범한 줄
SYNTHETIC_PAIRING = "synthetic0pairing0token0123"
PAIRING_LINES = ["Nabla chat engine is ready.", f"Token: {SYNTHETIC_PAIRING}", f"Pairing URL: http://127.0.0.1:5232/pair#token={SYNTHETIC_PAIRING}",
                 f"App link: nabla-engine://pair?url=x%23token%3D{SYNTHETIC_PAIRING}", "\u2588\u2580\u2580\u2588 \u2584\u2584 \u2588",
                 f"later line mentions {SYNTHETIC_PAIRING} again", "synthetic plain line"]
PAIRING_TEXT = "\n".join(PAIRING_LINES) + "\n"
# 꾸민 알림(R6-A A4) - stderr 가 먼저 그 값을 찍고(이름표 없이), 0.3초 뒤 stdout 이 ANSI 색과 시각을 앞에 붙인 이름표로 알린다
SYNTHETIC_DECORATED = "synthetic0decorated0token0456"
DECORATED_EARLY = f"early repeat {SYNTHETIC_DECORATED} on stderr\n"
DECORATED_LATE = f"\x1b[2m2026-11-20T10:00:00Z\x1b[0m \x1b[32mINFO\x1b[0m Token: {SYNTHETIC_DECORATED}\nsynthetic decorated companion\n"
DECORATED_JS = (f"process.stderr.write({json.dumps(DECORATED_EARLY)});\n"
                f"await new Promise((done) => setTimeout(done, 300));\nprocess.stdout.write({json.dumps(DECORATED_LATE)});\n")
# 띄우개 자신의 기록(serve-engine.log)에 닿는 setup 의 줄 - 띄우개가 `nabla engine setup: ` 을 앞에 붙인다
SYNTHETIC_SETUP = "synthetic0setup0marker0789"

FAKE_BIN = r"""
import { existsSync, renameSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
const here = dirname(fileURLToPath(import.meta.url));
const nabla = Object.fromEntries(Object.entries(process.env).filter(([k]) => k.toUpperCase().startsWith("NABLA_")));
// 이름만 적는다 - 값은 엔진이 받을 이름(NABLA_*)의 것만(가짜 setup 이 지은 경로 · 주소다)
writeFileSync(join(process.cwd(), "child-env.json"), JSON.stringify({ names: Object.keys(process.env), nabla, argv: process.argv.slice(2) }));
// 짝짓기 자격을 찍는 옛 빌드 흉내 - 두 출력 모두에 찍는다(값은 가짜다)
if (existsSync(join(here, "pairing"))) { process.stdout.write(PAIRING_TEXT); process.stderr.write(PAIRING_TEXT); }
if (existsSync(join(here, "decorated"))) { DECORATED_JS }
const port = process.argv[process.argv.indexOf("--port") + 1];
let listen = false;
try { listen = !!(await import("node:fs")).existsSync(join(here, "listen")); } catch {}
// 듣기 시작하면 그 사실과 PID 를 홈에 적는다(다 쓴 뒤 이름을 바꿔 반쯤 쓴 파일을 읽지 않게) - 시험이 포트를 찔러 보지 않고 이 사건을 기다린다
if (listen) {
  createServer(() => {}).listen(Number(port), "127.0.0.1", () => {
    writeFileSync(join(process.cwd(), "listening.tmp"), JSON.stringify({ pid: process.pid }));
    renameSync(join(process.cwd(), "listening.tmp"), join(process.cwd(), "listening.json"));
  });
  setInterval(() => {}, 1 << 30);
}
""".replace("PAIRING_TEXT", json.dumps(PAIRING_TEXT)).replace("DECORATED_JS", DECORATED_JS)

FAKE_SETUP = r"""
import json, os, sys
root = os.environ["NABLA_ROOT"]
with open(os.path.join(root, "setup-env.json"), "w", encoding="utf-8") as f:
    json.dump(sorted(os.environ), f)
server = sys.argv[sys.argv.index("--server") + 1]
if os.path.exists(os.path.join(root, "setup-notes")):
    # setup 이 사람 없이 바꾼 것을 알리는 줄(띄우개가 serve-engine.log 에 옮긴다) - 하나는 평범하고 하나는 가운데에 이름표를 싣는다
    sys.stderr.write("✓ synthetic setup companion\n✓ connection ready, Token: SYNTHETIC_SETUP\n")
print(f"NABLA_CONTROL_PLANE_URL={server}")
print("NABLA_CONNECTION_ID=chat-engine")
print(f"NABLA_CONNECTION_KEY_FILE={os.path.join(root, 'synthetic.key')}")
print(f"NABLA_EMBED_SECRET_FILE={os.path.join(root, 'synthetic.secret')}")
print(f"NABLA_APP_ORIGINS={server} http://localhost:5173 https://my-pc.synthetic.ts.net")
""".replace("SYNTHETIC_SETUP", SYNTHETIC_SETUP)


PROFILE: Path | None = None


@pytest.fixture(scope="module", autouse=True)
def launcher_profile(tmp_path_factory) -> None:
    """띄우개가 보는 사용자 프로필 - 이 모듈의 빈 임시 폴더다. 띄우개는 `%USERPROFILE%\\.t3` 를 라이브 T3 설치본으로 보고 그 안의 경로를 모두 거절하는데,
    T3 세션은 TEMP 를 그 아래에 두므로 이 기계의 프로필을 넘기면 tmp_path 의 홈이 모두 거절됐다. 라이브 설치본 검사를 재는 시험은 `.t3` 가 든 자기 프로필을
    따로 넘긴다(live_world). `AppData\\Local` 이 없으면 오래 도는 Windows PowerShell 이 모듈 분석 캐시를 현재 폴더(이 체크아웃)에 쓴다."""
    global PROFILE
    PROFILE = tmp_path_factory.mktemp("launcher-profile")
    (PROFILE / "AppData" / "Local").mkdir(parents=True)


def base_env(**extra: str) -> dict[str, str]:
    env = {name: os.environ[name] for name in BASE_NAMES if name in os.environ}
    env["USERPROFILE"] = str(PROFILE)
    env.update(extra)
    return env


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def node_version() -> str:
    return subprocess.run([NODE, "--version"], capture_output=True, text=True, timeout=30).stdout.strip().lstrip("v")


@pytest.fixture(scope="module")
def venv(tmp_path_factory) -> Path:
    """가짜 repo 의 `.venv` - 띄우개가 `<repo>\\.venv\\Scripts\\python.exe` 를 찾는다. 가짜 `backend.cli` 만 돌린다."""
    folder = tmp_path_factory.mktemp("launcher-venv") / ".venv"
    base = getattr(sys, "_base_executable", None) or sys.executable
    subprocess.run([base, "-m", "venv", "--without-pip", str(folder)], check=True, capture_output=True, timeout=300)
    return folder


def make_repo(base: Path, venv: Path) -> Path:
    """띄우개 사본이 사는 가짜 Nabla 체크아웃 - 스크립트 셋(띄우개가 dot-source 하는 것 포함) · venv · 가짜 setup · 개발판이 찾는 vite 자리."""
    repo = base / "repo"
    (repo / "scripts" / "windows").mkdir(parents=True)
    for name in ("serve-engine.ps1", "serve-engine-dev.ps1", "log-append.ps1", "engine-guard.ps1", "engine-log-filter.ps1"):
        if (SCRIPTS / name).exists():
            shutil.copyfile(SCRIPTS / name, repo / "scripts" / "windows" / name)
    shutil.copytree(venv, repo / ".venv")
    (repo / "backend").mkdir()
    (repo / "backend" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "backend" / "cli.py").write_text(FAKE_SETUP, encoding="utf-8")
    vite = repo / "frontend" / "node_modules" / "vite" / "dist" / "vite" / "bin"
    vite.mkdir(parents=True)
    (vite / "vite.js").write_text("", encoding="utf-8")
    return repo


def make_fork(base: Path, *, listen: bool = False, pairing: bool = False, decorated: bool = False) -> Path:
    fork = base / "fork"
    dist = fork / "apps" / "server" / "dist"
    (dist / "client").mkdir(parents=True)
    (dist / "bin.mjs").write_text(FAKE_BIN, encoding="utf-8")
    (dist / "client" / "index.html").write_text("<!doctype html>", encoding="utf-8")
    if listen:
        (dist / "listen").write_text("", encoding="utf-8")
    if pairing:
        (dist / "pairing").write_text("", encoding="utf-8")
    if decorated:
        (dist / "decorated").write_text("", encoding="utf-8")
    (fork / "docs" / "nabla").mkdir(parents=True)
    (fork / "docs" / "nabla" / "interface.md").write_text("synthetic fork", encoding="utf-8")
    (fork / "package.json").write_text(json.dumps({"engines": {"node": node_version()}}), encoding="utf-8")
    # 띄우개가 엔진 체크아웃으로 알아보는 둘째 표지 - 공개판에도 실리는 서버의 package.json(D685 M2.5)
    (fork / "apps" / "server" / "package.json").write_text(json.dumps({"name": "@nabla-engine/server", "version": "0.0.0"}), encoding="utf-8")
    bin_dir = fork / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "vp.cmd").write_text("@exit /b 0\r\n", encoding="utf-8")
    return fork


def make_root(base: Path) -> Path:
    root = base / "data"
    (root / "registry").mkdir(parents=True)
    return root


def run_script(script: Path, args: list[str], env: dict[str, str], timeout: float = 180) -> subprocess.CompletedProcess:
    return subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *args], env=env,
                          capture_output=True, timeout=timeout, encoding="utf-8", errors="replace")


def resident_args(fork: Path, home: Path, root: Path, port: int | None = None, node: Path | None = None) -> list[str]:
    """`port` 를 주지 않으면 빈 포트 하나 - 그 포트를 다시 재는 시험만 포트를 정해 넘긴다."""
    return ["-EngineRepo", str(fork), "-EngineHome", str(home), "-EngineNode", str(node or Path(NODE).parent), "-DataRoot", str(root),
            "-ControlPlane", CONTROL, "-Port", str(port or free_port()), "-AllowDirty"]


def listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def end_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=30)


def assert_clean(names: list[str], who: str = "the engine") -> None:
    upper = {name.upper() for name in names}
    leaked = sorted(name for name in CREDENTIALS if name.upper() in upper)
    assert leaked == [], f"{who} received {leaked}"
    for name in KEPT:
        assert name.upper() in upper, name


# ── 1) 자식 환경 ──────────────────────────────────────────────────────────────
def test_the_resident_engine_receives_no_credential_of_the_shell_that_started_it(tmp_path, venv):
    repo, fork, root, home = make_repo(tmp_path, venv), make_fork(tmp_path), make_root(tmp_path), tmp_path / "home"
    env, port = base_env(**CREDENTIALS, **KEPT), free_port()
    done = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", [*resident_args(fork, home, root, port), "-Start"], env)
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-1500:]
    child = json.loads((home / "child-env.json").read_text(encoding="utf-8"))
    assert_clean(child["names"])
    # setup 도 같은 규칙으로 뜬다 - 셸의 NABLA_* 가 setup 에 가면 그 자리의 열쇠 · 비밀을 읽고 쓴다(#663 R1). 얹는 것은 데이터 뿌리와 키링 봉인뿐이다
    setup = json.loads((root / "setup-env.json").read_text(encoding="utf-8"))
    assert_clean(setup, "nabla engine setup")
    assert sorted(name for name in setup if name.upper().startswith("NABLA_")) == ["NABLA_ROOT"] and "PYTHON_KEYRING_BACKEND" in setup
    # 엔진이 받을 이름은 setup 이 찍은 다섯 · 틀 출처뿐이고 값은 가짜 setup 의 것이다
    assert sorted(child["nabla"]) == sorted(["NABLA_CONTROL_PLANE_URL", "NABLA_CONNECTION_ID", "NABLA_CONNECTION_KEY_FILE", "NABLA_EMBED_SECRET_FILE",
                                             "NABLA_APP_ORIGINS", "NABLA_FRAME_ANCESTORS"])
    assert child["nabla"]["NABLA_APP_ORIGINS"] == f"{CONTROL} http://localhost:5173 https://my-pc.synthetic.ts.net"
    assert child["nabla"]["NABLA_CONTROL_PLANE_URL"] == CONTROL and child["nabla"]["NABLA_CONNECTION_KEY_FILE"] == str(root / "synthetic.key")
    assert child["argv"] == ["serve", "--base-dir", str(home), "--host", "127.0.0.1", "--port", str(port)]


def test_every_dev_process_starts_without_the_credentials_of_the_shell(tmp_path):
    """개발판은 -Start 가 개발 포트(8100 · 5273 · 43773 · 43733)에 진짜 넷을 띄우므로 스크립트째 돌리지 않는다 - 그 스크립트의 `Start-Step` 을 PowerShell 파서로 꺼내
    (dot-source 하는 규칙 파일과 함께) 엔진 단계와 같은 모양(cmd 를 거쳐 로그로)의 단계 하나를 가짜 node 스크립트로 띄우고, 그 자식이 받은 이름을 읽는다."""
    dump = tmp_path / "dump.mjs"
    dump.write_text('import { writeFileSync } from "node:fs";\nwriteFileSync(process.argv[2], JSON.stringify(Object.keys(process.env)));\n', encoding="utf-8")
    out = tmp_path / "names.json"
    harness = tmp_path / "harness.ps1"
    harness.write_text(r"""
param([string]$ScriptPath, [string]$Node, [string]$Dump, [string]$Out, [string]$Logs)
$ErrorActionPreference = 'Stop'
$guard = Join-Path (Split-Path -Parent $ScriptPath) 'engine-guard.ps1'
if (Test-Path -LiteralPath $guard) { . $guard }
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($ScriptPath, [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) { throw 'serve-engine-dev.ps1 has parse errors' }
foreach ($f in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) { Invoke-Expression $f.Extent.Text }
$logs = $Logs
$logFilter = Join-Path (Split-Path -Parent $ScriptPath) 'engine-log-filter.ps1'
$proc = Start-Step @{ exe = $Node; cwd = $Logs; log = 'engine'; argv = @($Dump, $Out); env = @{ T3CODE_PORT_OFFSET = '0'; NABLAENGINE_PORT_OFFSET = '0' } }
$proc.WaitForExit()
exit $proc.ExitCode
""", encoding="utf-8-sig")
    env = base_env(**CREDENTIALS, **KEPT)
    done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness), "-ScriptPath",
                           str(SCRIPTS / "serve-engine-dev.ps1"), "-Node", NODE, "-Dump", str(dump), "-Out", str(out), "-Logs", str(tmp_path)],
                          env=env, capture_output=True, timeout=120, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-1500:]
    names = json.loads(out.read_text(encoding="utf-8"))
    assert_clean(names)
    upper_names = {name.upper() for name in names}
    assert {"T3CODE_PORT_OFFSET", "NABLAENGINE_PORT_OFFSET"} <= upper_names      # 단계가 싣는 이름은 빼기 뒤에 얹힌다


def assert_masked(text: str, where: str) -> None:
    """가려진 기록 - 토큰 값이 어디에도 없고(주소 · 앱 링크 · 뒤의 줄 포함) QR 줄은 버리고, 평범한 줄은 그대로 남는다."""
    assert SYNTHETIC_PAIRING not in text, f"{where} holds the pairing token"
    assert "\u2588" not in text and "\u2580" not in text, f"{where} holds the QR block"
    assert "Token: <hidden>" in text and "synthetic plain line" in text and "Nabla chat engine is ready." in text, where


def test_the_resident_launcher_masks_the_pairing_token_in_every_log_file(tmp_path, venv):
    """옛 빌드가 짝짓기 자격을 stdout 과 stderr 에 찍어도 엔진 홈의 어느 기록 파일에도 닿지 않는다(#663 R1 - 예전에는 stderr 를 그대로 engine.err.log 에 베꼈다)."""
    repo, fork, root, home = make_repo(tmp_path, venv), make_fork(tmp_path, pairing=True), make_root(tmp_path), tmp_path / "home"
    (root / "setup-notes").write_text("", encoding="utf-8")              # setup 도 띄우개 자신의 기록에 닿는 줄을 찍는다(R6-A 의 약한 시험)
    done = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", [*resident_args(fork, home, root), "-Start"], base_env())
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-1500:]
    logs = home / "logs"
    for name in ("engine.out.log", "engine.err.log"):
        assert_masked((logs / name).read_text(encoding="utf-8"), name)
    for path in logs.iterdir():
        text = path.read_text(encoding="utf-8", errors="replace")
        assert SYNTHETIC_PAIRING not in text and SYNTHETIC_SETUP not in text, path.name
    # serve-engine.log 의 가리기 - setup 이 찍은 표지는 없고, 같이 찍은 평범한 줄은 닿았다(그 기록이 setup 의 줄을 받는다는 증거)
    own = (logs / "serve-engine.log").read_text(encoding="utf-8")
    assert "nabla engine setup: ✓ synthetic setup companion" in own and "Token: <hidden>" in own, own[-800:]


def test_the_resident_launcher_masks_a_decorated_token_and_its_earlier_repeat_on_the_other_stream(tmp_path, venv):
    """R6-A A4 - ANSI 색 · 시각이 앞에 붙은 알림도 가리고, 다른 출력(stderr)이 그 알림보다 먼저 같은 값을 찍어도 시작 묶음이 그 줄까지 가린다."""
    repo, fork, root, home = make_repo(tmp_path, venv), make_fork(tmp_path, decorated=True), make_root(tmp_path), tmp_path / "home"
    done = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", [*resident_args(fork, home, root), "-Start"], base_env())
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-1500:]
    out, err = ((home / "logs" / name).read_text(encoding="utf-8") for name in ("engine.out.log", "engine.err.log"))
    assert SYNTHETIC_DECORATED not in out + err
    assert "early repeat <hidden> on stderr" in err
    assert "2026-11-20T10:00:00Z INFO Token: <hidden>" in out and "synthetic decorated companion" in out and "\x1b" not in out


def test_the_dev_launcher_masks_the_pairing_token_in_its_step_logs(tmp_path):
    """개발판의 단계(엔진 단계와 같은 모양 - cmd 를 거쳐 로그로)가 두 출력에 짝짓기 자격을 찍어도 `engine-dev-*.log` 에 닿지 않는다(#663 R1)."""
    talk = tmp_path / "talk.mjs"
    talk.write_text(f"const text = {json.dumps(PAIRING_TEXT)};\nprocess.stdout.write(text);\nprocess.stderr.write(text);\n", encoding="utf-8")
    harness = tmp_path / "harness.ps1"
    harness.write_text(r"""
param([string]$ScriptPath, [string]$Node, [string]$Talk, [string]$Logs)
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path -Parent $ScriptPath) 'engine-guard.ps1')
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($ScriptPath, [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) { throw 'serve-engine-dev.ps1 has parse errors' }
foreach ($f in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) { Invoke-Expression $f.Extent.Text }
$logs = $Logs
$logFilter = Join-Path (Split-Path -Parent $ScriptPath) 'engine-log-filter.ps1'
$proc = Start-Step @{ exe = $Node; cwd = $Logs; log = 'engine'; argv = @($Talk); env = @{} }
$proc.WaitForExit()
exit $proc.ExitCode
""", encoding="utf-8-sig")
    done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness), "-ScriptPath", str(SCRIPTS / "serve-engine-dev.ps1"),
                           "-Node", NODE, "-Talk", str(talk), "-Logs", str(tmp_path)], env=base_env(), capture_output=True, timeout=120,
                          encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-1500:]
    text = (tmp_path / "engine-dev-engine.log").read_text(encoding="utf-8")
    assert_masked(text, "engine-dev-engine.log")
    assert text.count("synthetic plain line") == 2                       # 두 출력이 모두 닿는다


def test_the_dev_launcher_masks_a_decorated_token_and_its_earlier_repeat(tmp_path):
    """R6-A A4 - 개발판의 거르개도 꾸민 알림을 가리고, 그 알림보다 먼저 같은 값을 찍은 줄을 시작 묶음으로 가린다."""
    talk = tmp_path / "talk.mjs"
    talk.write_text(DECORATED_JS, encoding="utf-8")
    harness = tmp_path / "harness.ps1"
    harness.write_text(r"""
param([string]$ScriptPath, [string]$Node, [string]$Talk, [string]$Logs)
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path -Parent $ScriptPath) 'engine-guard.ps1')
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($ScriptPath, [ref]$tokens, [ref]$errors)
if ($errors.Count -gt 0) { throw 'serve-engine-dev.ps1 has parse errors' }
foreach ($f in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $true)) { Invoke-Expression $f.Extent.Text }
$logs = $Logs
$logFilter = Join-Path (Split-Path -Parent $ScriptPath) 'engine-log-filter.ps1'
$proc = Start-Step @{ exe = $Node; cwd = $Logs; log = 'engine'; argv = @($Talk); env = @{} }
$proc.WaitForExit()
exit $proc.ExitCode
""", encoding="utf-8-sig")
    done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness), "-ScriptPath", str(SCRIPTS / "serve-engine-dev.ps1"),
                           "-Node", NODE, "-Talk", str(talk), "-Logs", str(tmp_path)], env=base_env(), capture_output=True, timeout=120,
                          encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-1500:]
    text = (tmp_path / "engine-dev-engine.log").read_text(encoding="utf-8")
    assert SYNTHETIC_DECORATED not in text and "early repeat <hidden> on stderr" in text
    assert "2026-11-20T10:00:00Z INFO Token: <hidden>" in text and "synthetic decorated companion" in text


class HeldFile:
    """다른 프로세스가 쓰는 중인 기록 파일 - 읽기만 허락하고(FILE_SHARE_READ) 쓰기는 막는 핸들을 쥔다. 띄우개 둘이 같은 `serve-engine.log` 를 함께 쓰는
    순간(-Stop 이 엔진을 끈 그때 돌던 -Start 가 엔진의 끝을 적는다)을 사건으로 만든다."""

    def __init__(self, path: Path) -> None:
        import ctypes
        from ctypes import wintypes

        self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32.CreateFileW.restype = wintypes.HANDLE
        self._k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        self._k32.CloseHandle.argtypes = [wintypes.HANDLE]
        # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING
        self._handle = self._k32.CreateFileW(str(path), 0x80000000, 0x1, None, 3, 0, None)
        assert self._handle not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()

    def release(self) -> None:
        if self._handle is not None:
            self._k32.CloseHandle(self._handle)
            self._handle = None


def test_a_log_line_never_changes_the_exit_code_while_another_launcher_holds_the_log(tmp_path, venv):
    """같은 `serve-engine.log` 를 남이 쥐고 있는 동안 띄우개가 그 파일에 줄을 쓴다 - 예전에는 Get-Content -Tail · Add-Content 가 공유 위반으로 trap 에 가
    엔진은 제대로 돌고 끝났는데 종료 코드가 1 이었다(감사 B/P3 - -Stop 이 엔진을 끈 순간 돌던 -Start 가 같은 파일에 적어 -n 4 에서 일곱에 셋 실패).
    이제 쓰는 쪽은 그 핸들이 풀릴 때까지 다시 열고, 풀린 뒤 두 줄 모두 남는다."""
    repo, fork, root, home = make_repo(tmp_path, venv), make_fork(tmp_path), make_root(tmp_path), tmp_path / "home"
    (home / "logs").mkdir(parents=True)
    log = home / "logs" / "serve-engine.log"
    log.write_bytes(b"")
    held = HeldFile(log)
    output = tmp_path / "start.out"
    with output.open("w", encoding="utf-8") as sink:
        started = subprocess.Popen([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(repo / "scripts" / "windows" / "serve-engine.ps1"),
                                    *resident_args(fork, home, root), "-Start"], env=base_env(), stdout=sink, stderr=subprocess.STDOUT)
        try:
            # 가짜 엔진이 떴다 = 띄우개가 `started the engine` 을 쓰려는 중이다(Process.Start 바로 뒤). 1초 더 쥐어 그 쓰기가 쥔 핸들과 부딪치게 한다
            deadline = time.monotonic() + 120
            while not (home / "child-env.json").exists() and started.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
            time.sleep(1.0)
        finally:
            held.release()
        try:
            code = started.wait(120)
        finally:
            if started.poll() is None:
                end_tree(started.pid)
    text = output.read_text(encoding="utf-8", errors="replace")
    assert (home / "child-env.json").exists(), text
    assert code == 0, text
    written = log.read_text(encoding="utf-8")
    assert "started the engine" in written and "the engine exited with code 0" in written, written


# ── 2) -Stop · -Start 의 엔진 식별 ────────────────────────────────────────────
def wait_for(condition, what: str, process: subprocess.Popen, output: Path, timeout: float = 120) -> None:
    """사건 하나를 기다린다 - 그 사이 띄우개가 끝나면 그 출력과 함께 곧바로 실패한다(포트를 시간으로 찔러 보지 않는다)."""
    deadline = time.monotonic() + timeout
    while not condition():
        assert process.poll() is None, output.read_text(encoding="utf-8", errors="replace")
        assert time.monotonic() < deadline, f"{what} did not happen in {timeout:.0f} s"
        time.sleep(0.2)


def test_stop_and_start_never_take_an_engine_of_the_same_build_with_another_home_for_their_own(tmp_path, venv):
    """같은 빌드 · 같은 포트라도 홈이 다른 엔진은 남이다(-Stop 은 끄지 않고 -Start 는 거절한다). 같은 빌드 · 같은 홈 · 같은 포트면 node.exe 의 **자리**가 달라도
    제 것이다 - 툴체인을 올린 뒤처럼 엔진은 옛 자리의 node(여기서는 그 하드 링크)로 돌고 띄우개는 새 자리로 부른다. 예전에는 그 엔진을 남으로 보아 keep-alive 의
    -Start 가 1분마다 거절하고 -Stop 도 끄지 못했다(#663 재검토).
    기다림은 사건으로 잰다(감사 B/P3 - 포트를 0.3초마다 찔러 보던 때 -n 4 에서 한 번 실패했다). 가짜 엔진이 듣기 시작하면 `listening.json` 을 쓰고, 끈 뒤에는
    띄우개가 끝나기(엔진의 두 파이프가 닫히고 그 프로세스가 끝났다)를 기다린다."""
    repo, fork, root = make_repo(tmp_path, venv), make_fork(tmp_path, listen=True), make_root(tmp_path)
    script = repo / "scripts" / "windows" / "serve-engine.ps1"
    home, other = tmp_path / "home", tmp_path / "other-home"
    old_node = tmp_path / "old-toolchain"
    old_node.mkdir()
    try:
        os.link(NODE, old_node / "node.exe")
    except OSError:
        shutil.copy2(NODE, old_node / "node.exe")
    env, port = base_env(), free_port()
    assert not listening(port), f"port {port} is taken - the test needs it free"
    output = tmp_path / "start.out"
    log = output.open("w", encoding="utf-8")
    started = subprocess.Popen([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                                *resident_args(fork, home, root, port, node=old_node), "-Start"], env=env, stdout=log, stderr=subprocess.STDOUT)
    engine_pid = None
    try:
        wait_for((home / "listening.json").exists, "the fake engine listening", started, output)
        engine_pid = json.loads((home / "listening.json").read_text(encoding="utf-8"))["pid"]
        assert listening(port)
        refusal = "not the engine this script would start with these arguments"
        # 같은 빌드 · 같은 포트지만 홈이 다르다 - 그 엔진은 이 홈의 것이 아니다
        stop_other = run_script(script, [*resident_args(fork, other, root, port), "-Stop"], env)
        assert stop_other.returncode == 2 and refusal in stop_other.stderr, stop_other.stdout + stop_other.stderr
        assert listening(port) and started.poll() is None
        start_other = run_script(script, [*resident_args(fork, other, root, port), "-Start"], env)
        assert start_other.returncode == 2 and refusal in start_other.stderr, start_other.stdout + start_other.stderr
        assert not (other / "child-env.json").exists() and listening(port)
        # 같은 홈 · 새 자리의 node - 제 엔진이 이미 돈다(0), 다른 node 로 돈다고 알리기만 한다
        again = run_script(script, [*resident_args(fork, home, root, port), "-Start"], env)
        assert again.returncode == 0 and "already listens" in again.stdout, again.stdout + again.stderr
        assert str(old_node / "node.exe").lower() in again.stderr.lower() and "-Stop" in again.stderr, again.stderr
        # 찍기는 같은 홈의 엔진을 알아본다
        dry = run_script(script, [*resident_args(fork, home, root, port), "-Stop", "-WhatIf"], env)
        assert dry.returncode == 0 and "Would stop the engine" in dry.stdout, dry.stdout + dry.stderr
        # 같은 홈이면 끈다 - node 의 자리가 달라도
        stop = run_script(script, [*resident_args(fork, home, root, port), "-Stop"], env)
        assert stop.returncode == 0 and f"Stopped the engine (pid {engine_pid})" in stop.stdout, stop.stdout + stop.stderr
        # 띄우개는 엔진의 두 파이프가 닫히고 그 프로세스가 끝난 뒤에야 끝난다 - 그 뒤에는 아무도 그 포트를 듣지 않는다
        assert started.wait(60) == 1, output.read_text(encoding="utf-8", errors="replace")      # taskkill 로 끝난 엔진은 비정상 종료다
        assert not listening(port)
    finally:
        if started.poll() is None:
            end_tree(started.pid)
        log.close()
        if listening(port) and engine_pid is not None:
            end_tree(engine_pid)                                          # 이 시험이 띄운 가짜 엔진의 PID 다(이름으로 죽이지 않는다)


def test_the_resident_launcher_writes_its_startup_block_when_both_pipes_end_before_the_engine_exits(tmp_path):
    """R7-A F6 - 두 출력이 시작 묶음의 기한 전에 끝나고 엔진은 살아 있으면, 쥔 줄을 엔진이 끝나기를 기다리기 **전에** 쓴다(전에는 엔진이 끝날 때까지 기록이 비었다).
    띄우개의 읽기 고리를 그대로 꺼내 가짜 엔진에 돌린다 - 두 출력은 곧바로 끝나는 메모리 흐름이고, `WaitForExit` 가 불린 그때의 두 기록 파일을 잰다.
    Windows 의 node 는 제 표준 출력을 닫을 수 없어(libuv 가 0 ~ 2 를 닫지 않는다) 진짜 가짜 엔진으로는 이 꼴을 만들 수 없다."""
    harness = r"""
param([string]$ScriptPath, [string]$GuardPath, [string]$Logs)
. $GuardPath
$text = [IO.File]::ReadAllText($ScriptPath)
$from = $text.IndexOf('$utf8 = New-Object Text.UTF8Encoding')
$to = $text.IndexOf('if ($readFailed) { exit 1 }')
if ($from -lt 0 -or $to -le $from) { throw 'the read loop of serve-engine.ps1 moved' }
$outLog = Join-Path $Logs 'engine.out.log'; $errLog = Join-Path $Logs 'engine.err.log'
function Write-Log([string]$message) { }
function Read-Shared([string]$path) {
    $stream = New-Object IO.FileStream($path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try { return (New-Object IO.StreamReader($stream)).ReadToEnd() } finally { $stream.Dispose() }
}
function New-Ended([string]$line) { return New-Object IO.StreamReader((New-Object IO.MemoryStream(,[Text.Encoding]::UTF8.GetBytes($line + "`n")))) }
$script:atWait = @('not called', 'not called')
$engine = [pscustomobject]@{ Id = 0; HasExited = $false; ExitCode = 0
                             StandardOutput = (New-Ended 'synthetic held line on stdout'); StandardError = (New-Ended 'synthetic held line on stderr') }
$engine | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { $script:atWait = @((Read-Shared $outLog), (Read-Shared $errLog)); $this.HasExited = $true }
Invoke-Expression $text.Substring($from, $to - $from)
ConvertTo-Json -Compress -InputObject @($script:atWait)
"""
    (tmp_path / "harness.ps1").write_text(harness, encoding="utf-8-sig")
    (tmp_path / "logs").mkdir()
    done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp_path / "harness.ps1"),
                           "-ScriptPath", str(SCRIPTS / "serve-engine.ps1"), "-GuardPath", str(SCRIPTS / "engine-guard.ps1"), "-Logs", str(tmp_path / "logs")],
                          capture_output=True, timeout=120, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-1500:]
    out, err = json.loads(done.stdout.strip().splitlines()[-1])
    assert "synthetic held line on stdout" in out and "synthetic held line on stderr" in err, (out, err)


def test_the_engine_identity_is_node_and_the_whole_argument_line():
    """`Test-OwnEngine` 을 꺼내 가짜 프로세스 기록에 돌린다 - 같은 빌드 · 다른 홈, 명령줄에 빌드 경로가 들어 있을 뿐인 남, node.exe 가 아닌 실행 파일, 읽지 못한
    프로세스(다른 사용자의 것은 실행 파일 자리가 비어 온다)는 남이다. node.exe 의 자리만 다른 같은 인자는 제 것이다(툴체인을 올린 뒤, #663 재검토)."""
    harness = r"""
param([string]$ScriptPath)
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($ScriptPath, [ref]$tokens, [ref]$errors)
foreach ($f in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -in @('Test-OwnEngine', 'Get-CommandArgs', 'Get-EngineCommandLine', 'Format-Arg') }, $true)) { Invoke-Expression $f.Extent.Text }
$node = 'C:\synthetic\node\node.exe'; $bin = 'C:\synthetic\fork\apps\server\dist\bin.mjs'
$line = Get-EngineCommandLine $node @($bin, 'serve', '--base-dir', 'C:\synthetic\home', '--host', '127.0.0.1', '--port', '8062')
$rec = { param($exe, $cmd) [pscustomobject]@{ Name = 'node.exe'; ExecutablePath = $exe; CommandLine = $cmd } }
@(
  (Test-OwnEngine (& $rec $node $line) $node $line),
  (Test-OwnEngine (& $rec $node ($line.Replace('C:\synthetic\home', 'C:\synthetic\other-home'))) $node $line),
  (Test-OwnEngine (& $rec $node ('"' + $node + '" C:\synthetic\tool.js --watch ' + $bin + ' serve')) $node $line),
  (Test-OwnEngine (& $rec 'C:\synthetic\other\node.exe' $line) $node $line),
  (Test-OwnEngine (& $rec 'C:\synthetic\other\node.exe' ('"C:\synthetic\other\node.exe" ' + $line.Substring($node.Length + 3))) $node $line),
  (Test-OwnEngine (& $rec 'C:\synthetic\other\node.exe' ('C:\synthetic\other\node.exe ' + $line.Substring($node.Length + 3))) $node $line),
  (Test-OwnEngine (& $rec 'C:\synthetic\other\node.exe' ('"C:\synthetic\other\node.exe" ' + $line.Substring($node.Length + 3).Replace('C:\synthetic\home', 'C:\synthetic\other-home'))) $node $line),
  (Test-OwnEngine (& $rec 'C:\synthetic\other\python.exe' $line) $node $line),
  (Test-OwnEngine (& $rec $null $line) $node $line),
  (Test-OwnEngine $null $node $line)
) | ConvertTo-Json -Compress
"""
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "harness.ps1"
        path.write_text(harness, encoding="utf-8-sig")
        done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path), "-ScriptPath", str(SCRIPTS / "serve-engine.ps1")],
                              env=base_env(), capture_output=True, timeout=120, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr[-1500:]
    assert json.loads(done.stdout.strip().splitlines()[-1]) == [True, False, False, True, True, True, False, False, False, False]


# ── 3) 부모 폴더의 junction ───────────────────────────────────────────────────
def junction(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.fixture
def live_world(tmp_path, venv):
    """라이브 설치본 대신 쓰는 임시 프로필(`USERPROFILE` 을 바꿔 띄운다)의 `.t3` 와, 그 안으로 가는 junction 을 부모로 가진 경로들."""
    profile = tmp_path / "profile"
    (profile / ".t3" / "userdata").mkdir(parents=True)
    junction(tmp_path / "outside" / "via", profile / ".t3")
    repo, fork, root = make_repo(tmp_path, venv), make_fork(tmp_path), make_root(tmp_path)
    env = base_env(USERPROFILE=str(profile))
    return tmp_path, profile, repo, fork, root, env


@pytest.mark.parametrize("child", ["userdata", "new-home"])      # 있는 자식 · 아직 없는 자식
def test_the_resident_launcher_refuses_a_home_below_a_junction_into_the_live_install(live_world, child):
    tmp_path, profile, repo, fork, root, env = live_world
    home = tmp_path / "outside" / "via" / child
    done = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", resident_args(fork, home, root), env)
    assert done.returncode == 2 and "live T3 install folder" in done.stderr, done.stdout + done.stderr
    assert not (profile / ".t3" / "new-home").exists()


def short_path(path: Path) -> str:
    done = subprocess.run(f'cmd /d /c for %I in ("{path}") do @echo %~sI', capture_output=True, text=True, timeout=30, shell=False)
    return done.stdout.strip()


def test_the_resident_launcher_refuses_the_short_name_of_the_live_install(live_world):
    """8.3 짧은 이름(`T3~1`)은 글자로는 `.t3` 가 아니다 - 운영체제가 푼 최종 자리로 재야 잡힌다(이 볼륨이 짧은 이름을 짓지 않으면 잴 것이 없다)."""
    tmp_path, profile, repo, fork, root, env = live_world
    short = short_path(profile / ".t3")
    if not short or short.lower().endswith("\\.t3"):
        pytest.skip("this volume does not make 8.3 short names")
    done = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", resident_args(fork, Path(short) / "new-home", root), env)
    assert done.returncode == 2 and "live T3 install folder" in done.stderr, done.stdout + done.stderr


def test_the_resident_launcher_still_plans_an_ordinary_home(live_world):
    tmp_path, profile, repo, fork, root, env = live_world
    done = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", resident_args(fork, tmp_path / "plain-home", root), env)
    assert done.returncode == 0 and "dry run, nothing started" in done.stdout, done.stdout + done.stderr


@pytest.mark.parametrize("child", ["userdata", "new-home"])
def test_the_dev_launcher_refuses_a_home_below_a_junction_into_the_live_install(live_world, child):
    tmp_path, profile, repo, fork, root, env = live_world
    args = ["-DataRoot", str(tmp_path / "scratch"), "-EngineRepo", str(fork), "-EngineHome", str(tmp_path / "outside" / "via" / child)]
    done = run_script(repo / "scripts" / "windows" / "serve-engine-dev.ps1", args, env)
    assert done.returncode == 2 and "live T3 install folder" in done.stderr, done.stdout + done.stderr
    plain = run_script(repo / "scripts" / "windows" / "serve-engine-dev.ps1", [*args[:-1], str(tmp_path / "plain-home")], env)
    assert plain.returncode == 0 and "dry run, nothing started" in plain.stdout, plain.stdout + plain.stderr


# ── 4) 공유 경로(UNC) · 홈 안의 링크 ─────────────────────────────────────────
def loopback(path: Path) -> str:
    """같은 폴더를 이 PC 의 관리 공유로 부르는 UNC 경로(`\\\\localhost\\C$\\...`) - 운영체제가 푼 최종 자리도 UNC 라 드라이브 경로와 글자가 맞지 않는다."""
    drive, rest = os.path.splitdrive(str(path))
    return f"\\\\localhost\\{drive[0]}$" + rest


@pytest.fixture
def share(live_world):
    if not os.path.exists(loopback(live_world[0])):
        pytest.skip("this PC does not reach its own drive through \\\\localhost\\<drive>$")
    return live_world


def dev_args(tmp_path: Path, fork: Path, home: str) -> list[str]:
    return ["-DataRoot", str(tmp_path / "scratch"), "-EngineRepo", str(fork), "-EngineHome", home]


@pytest.mark.parametrize("child", ["userdata", "new-home"])
def test_both_launchers_refuse_a_unc_path_into_the_live_install(share, child):
    """`\\\\localhost\\C$\\...\\.t3\\<child>` 는 글자로도, 운영체제가 푼 최종 자리(UNC)로도 `C:\\...\\.t3` 와 맞지 않아 지나갔다(#663 재검토)."""
    tmp_path, profile, repo, fork, root, env = share
    home = loopback(profile / ".t3" / child)
    resident = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", resident_args(fork, Path(home), root), env)
    assert resident.returncode == 2 and "not a local drive path" in resident.stderr, resident.stdout + resident.stderr
    dev = run_script(repo / "scripts" / "windows" / "serve-engine-dev.ps1", dev_args(tmp_path, fork, home), env)
    assert dev.returncode == 2 and "not a local drive path" in dev.stderr, dev.stdout + dev.stderr
    assert not (profile / ".t3" / "new-home").exists()


def test_the_resident_launcher_refuses_a_drive_path_that_resolves_to_a_share(share):
    """드라이브 글자로 시작해도 운영체제가 푼 자리가 공유면 거절한다 - `net use` 로 이은 드라이브가 그렇다. 여기서는 그 자리를 UNC 로 가는 심볼릭 링크로 만든다."""
    tmp_path, profile, repo, fork, root, env = share
    link = tmp_path / "outside" / "mapped"
    done = subprocess.run(["cmd", "/d", "/c", "mklink", "/D", str(link), loopback(profile / ".t3")], capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        pytest.skip("this account cannot make symbolic links")
    run = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", resident_args(fork, link / "new-home", root), env)
    assert run.returncode == 2 and "not a local drive path" in run.stderr, run.stdout + run.stderr
    assert not (profile / ".t3" / "new-home").exists()


def linked_home(tmp_path: Path, profile: Path, kind: str) -> Path:
    """있는 홈 안의 칸이 라이브 설치본으로 간다 - `userdata` 가 junction 이거나, `userdata` 안의 DB 파일이 설치본 DB 의 하드 링크다."""
    home = tmp_path / "linked-home"
    live_db = profile / ".t3" / "userdata" / "state.sqlite"
    live_db.write_bytes(b"synthetic")
    if kind == "junction":
        home.mkdir()
        junction(home / "userdata", profile / ".t3" / "userdata")
    else:
        (home / "userdata").mkdir(parents=True)
        os.link(live_db, home / "userdata" / "state.sqlite")
    return home


@pytest.mark.parametrize("kind", ["junction", "hardlink"])
def test_both_launchers_refuse_a_home_that_holds_a_link(live_world, kind):
    """네 경로만 풀면 홈 안의 `userdata` junction 은 지나가고, 엔진은 `<home>\\userdata` 에 DB 를 쓰므로 설치본 DB 에 쓴다(#663 재검토)."""
    tmp_path, profile, repo, fork, root, env = live_world
    home = linked_home(tmp_path, profile, kind)
    resident = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", resident_args(fork, home, root), env)
    assert resident.returncode == 2 and "holds a link" in resident.stderr, resident.stdout + resident.stderr
    dev = run_script(repo / "scripts" / "windows" / "serve-engine-dev.ps1", dev_args(tmp_path, fork, str(home)), env)
    assert dev.returncode == 2 and "holds a link" in dev.stderr, dev.stdout + dev.stderr
    assert (profile / ".t3" / "userdata" / "state.sqlite").read_bytes() == b"synthetic"
    if kind == "hardlink":                                               # 그 칸을 이름으로 대고, 지워도 다른 이름의 파일은 남는다고 말한다
        named = str(home / "userdata" / "state.sqlite")
        for run in (resident, dev):
            assert named in run.stderr and "the file under its other name stays" in run.stderr, run.stderr


def test_both_launchers_start_a_home_whose_hard_links_all_stay_inside_it(live_world):
    """포크는 파일을 임시 이름으로 쓴 뒤 하드 링크로 내놓고 임시 이름을 지운다 - 그 사이에 엔진이 끝나면 이름이 둘인 파일이 홈 안에 남는다
    (`userdata\\.environment-id-*` · `userdata\\.v2-import-<pid>-*\\snapshot.sqlite`). 두 이름이 모두 홈 안이면 엔진 자신의 것이다 - 예전에는 거절해
    keep-alive 의 -Start 가 엔진 자신의 정리가 돌기 전에 매번 멈췄다(감사 B/P3). 셋째 이름이 홈 밖에 생기면 다시 거절한다."""
    tmp_path, profile, repo, fork, root, env = live_world
    home = tmp_path / "leftover-home"
    userdata = home / "userdata"
    (userdata / ".v2-import-4242-AbC123").mkdir(parents=True)
    (userdata / ".v2-import-4242-AbC123" / "snapshot.sqlite").write_bytes(b"synthetic")
    os.link(userdata / ".v2-import-4242-AbC123" / "snapshot.sqlite", userdata / "statev2.sqlite")
    (userdata / ".environment-id-Zz9").write_text("synthetic\n", encoding="utf-8")
    os.link(userdata / ".environment-id-Zz9", userdata / "environment-id")
    resident = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", resident_args(fork, home, root), env)
    assert resident.returncode == 0 and "dry run, nothing started" in resident.stdout, resident.stdout + resident.stderr
    dev = run_script(repo / "scripts" / "windows" / "serve-engine-dev.ps1", dev_args(tmp_path, fork, str(home)), env)
    assert dev.returncode == 0 and "dry run, nothing started" in dev.stdout, dev.stdout + dev.stderr
    os.link(userdata / "statev2.sqlite", tmp_path / "outside-name")
    again = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", resident_args(fork, home, root), env)
    assert again.returncode == 2 and "holds a link" in again.stderr, again.stdout + again.stderr
    assert "statev2.sqlite" in again.stderr or "snapshot.sqlite" in again.stderr, again.stderr
    # 문장은 잰 만큼만 말한다 - 넷째 칸부터는 찾지 않으므로 '홈 밖에 있다' 가 아니라 '첫 세 칸에서 찾지 못했다' 다(재검토)
    assert "could not find in the first three levels of the engine home" in again.stderr, again.stderr


def deny_listing(folder: Path) -> bool:
    """이 계정이 그 폴더의 목록을 읽지 못하게 한다(icacls 거부 줄) - 주인은 ACL 을 다시 바꿀 수 있으므로 allow_listing 이 되돌린다."""
    user = os.environ.get("USERNAME", "")
    if not user:
        return False
    done = subprocess.run(["icacls", str(folder), "/deny", f"{user}:(RD)"], capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        return False
    try:
        os.listdir(folder)
    except PermissionError:
        return True
    allow_listing(folder)
    return False


def allow_listing(folder: Path) -> None:
    subprocess.run(["icacls", str(folder), "/remove:d", os.environ.get("USERNAME", "")], capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("level", ["second", "third"])
def test_both_launchers_refuse_a_home_folder_they_cannot_read_and_name_it(live_world, level):
    """열 수 없는 폴더는 그 안에 링크가 있는지 모르는 자리다 - 거절(2)하고 그 자리를 댄다. 예전에는 셋째 칸(이름이 둘인 파일이 있을 때만 연다)이나 둘째 칸의
    열기 실패가 trap 으로 가 'Error:' 와 1 로 끝났다(재검토 - 감독은 같은 자리를 `unreadable` 로 거절한다)."""
    tmp_path, profile, repo, fork, root, env = live_world
    home = tmp_path / "locked-home"
    (home / "userdata").mkdir(parents=True)
    if level == "second":
        locked = home / "userdata"
    else:
        locked = home / "userdata" / "worktrees"
        locked.mkdir()
        # 이름이 둘인 파일이 있어야 셋째 칸을 연다 - 두 이름 모두 홈 안이다
        (home / "userdata" / ".environment-id-Zz9").write_text("synthetic\n", encoding="utf-8")
        os.link(home / "userdata" / ".environment-id-Zz9", home / "userdata" / "environment-id")
    if not deny_listing(locked):
        pytest.skip("this account cannot take its own listing right away with icacls")
    try:
        resident = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", resident_args(fork, home, root), env)
        dev = run_script(repo / "scripts" / "windows" / "serve-engine-dev.ps1", dev_args(tmp_path, fork, str(home)), env)
    finally:
        allow_listing(locked)
    for run in (resident, dev):
        assert run.returncode == 2 and f"cannot read {locked}" in run.stderr, run.stdout + run.stderr


# ── 5) 엔진 체크아웃의 기본 자리(D685 M2.5) ────────────────────────────────────
def git(repo: Path, *args: str) -> None:
    done = subprocess.run(["git", "-C", str(repo), "-c", "user.name=synthetic", "-c", "user.email=synthetic@example.invalid",
                           "-c", "core.autocrlf=false", *args], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_resident_launcher_defaults_to_the_monorepo_runtime_and_counts_only_its_changes(tmp_path, venv):
    """`-EngineRepo` 를 주지 않으면 이 모노레포의 `runtime` 폴더이고, 커밋되지 않은 변경은 그 아래만 센다 - 모노레포의 다른 폴더를 고친 것은 엔진의 코드가 아니다."""
    repo, root = make_repo(tmp_path, venv), make_root(tmp_path)
    runtime = repo / "runtime"
    shutil.move(str(make_fork(tmp_path)), str(runtime))
    shutil.rmtree(runtime / "docs")                       # 공개판의 모양 - `runtime/docs/**` 는 공개판에 실리지 않는다(oss_manifest)
    (repo / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "synthetic")
    (repo / "backend" / "synthetic_edit.py").write_text("# not the engine's code\n", encoding="utf-8")
    args = ["-EngineHome", str(tmp_path / "home"), "-EngineNode", str(Path(NODE).parent), "-DataRoot", str(root), "-ControlPlane", CONTROL,
            "-Port", str(free_port())]
    script = repo / "scripts" / "windows" / "serve-engine.ps1"
    planned = run_script(script, args, base_env())
    assert planned.returncode == 0, planned.stdout + planned.stderr
    assert f"fork:        {runtime} @ " in planned.stdout and "(clean)" in planned.stdout, planned.stdout
    (runtime / "apps" / "server" / "synthetic_edit.txt").write_text("the engine's own change\n", encoding="utf-8")
    refused = run_script(script, args, base_env())
    assert refused.returncode == 2 and f"{runtime} has uncommitted changes" in refused.stderr, refused.stdout + refused.stderr
    assert "synthetic_edit.py" not in refused.stderr


def test_without_a_monorepo_runtime_the_resident_launcher_keeps_the_separate_checkout(tmp_path, venv):
    """모노레포에 엔진 체크아웃이 없으면 예전 자리(사용자 프로필의 `nabla-chat-engine`)다 - 임시 프로필이라 그 자리는 비어 있고 그 이름으로 거절한다."""
    repo, root = make_repo(tmp_path, venv), make_root(tmp_path)
    profile = tmp_path / "profile"
    profile.mkdir()
    args = ["-EngineHome", str(tmp_path / "home"), "-EngineNode", str(Path(NODE).parent), "-DataRoot", str(root), "-ControlPlane", CONTROL,
            "-Port", str(free_port()), "-AllowDirty"]
    done = run_script(repo / "scripts" / "windows" / "serve-engine.ps1", args, base_env(USERPROFILE=str(profile)))
    assert done.returncode == 2 and f"{profile / 'nabla-chat-engine'} is not the chat engine fork checkout" in done.stderr, done.stdout + done.stderr


# ── 6) restart-services.ps1 이 세는 Chat 차례(D685 M2.5) ────────────────────────
#: 가짜 API 의 답 - 경로의 첫 칸이 판의 이름이다(`/<판>/api/engine/threads?active=1`). 셸의 countWork 와 같은 셈을 잰다
ENGINE_ANSWERS = {
    "two-turns": (200, {"engine": "on", "threads": [{"threadId": "t1", "title": "A"}, {"threadId": "t2", "title": "B"}], "unchecked": 0}),
    "unchecked": (200, {"engine": "on", "threads": [], "unchecked": 2}),
    "silent": (200, {"engine": "on", "threads": []}),                                   # 켜진 엔진이 수를 말하지 않으면 하나다
    "off": (200, {"engine": "off", "threads": [], "unchecked": 5}),                     # 엔진이 없으면 확인 못 한 차례도 없다
    "unowned": (200, {"engine": "unowned", "threads": [{"threadId": "x"}], "unchecked": 3}),   # 감독하지 않는 엔진 - 끊길 차례가 없다
    "idle": (200, {"engine": "on", "threads": [], "unchecked": 0}),
    "unreachable": (503, {"error": {"code": "engine_unreachable"}}),
    "no-list": (200, {"engine": "on"}),
    # 사람이 따로 띄운 엔진 - 상태의 `managed` 가 null 이다. 백엔드를 다시 띄워도 그 엔진은 끝나지 않으므로 도는 차례가 있어도 막지 않는다
    "external-turns": (200, {"engine": "on", "threads": [{"threadId": "e1", "title": "E"}], "unchecked": 4}),
}
#: 이 판들의 `/api/engine/status` 는 감독하지 않는 엔진이다(`managed: null`). 그 밖의 판은 백엔드가 감독하는 엔진이다
EXTERNAL_ENGINES = {"external-turns"}
RESTART_TOKEN = "synthetic-restart-token-0123456789abcdef"


@pytest.fixture
def fake_api():
    """판마다 다른 답을 내는 가짜 Nabla API - 받은 요청(경로와 Authorization)을 적는다."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    seen: list[tuple[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server 의 이름
            seen.append((self.path, self.headers.get("Authorization", "")))
            name, _, rest = self.path.lstrip("/").partition("/")
            if rest == "api/engine/status":
                status, doc = 200, {"managed": None if name in EXTERNAL_ENGINES else {"state": "running"}}
            else:
                status, doc = ENGINE_ANSWERS.get(name, (404, {}))
            body = json.dumps(doc).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", seen
    server.shutdown()
    server.server_close()


RESTART_HARNESS = r"""
param([string]$ScriptPath, [string]$Base, [string]$Names, [string]$TokenDir)
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($ScriptPath, [ref]$tokens, [ref]$errors)
foreach ($f in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -in @('Get-ApiHeaders', 'Get-EngineWork', 'Test-EngineBusy', 'Show-EngineState') }, $true)) { Invoke-Expression $f.Extent.Text }
$script:ApiHeaders = $null
$backend = @(@{ Repo = $TokenDir })
$api = "$Base/idle"
$before = Show-EngineState 6>&1 | Out-String
$out = @()
foreach ($name in $Names.Split(',')) {
    $api = "$Base/$name"
    $w = Get-EngineWork
    $out += [pscustomobject]@{ name = $name; known = [bool]$w.Known; turns = @($w.Turns).Count; unchecked = [int]$w.Unchecked; busy = [bool](Test-EngineBusy $w) }
    # 첫 물음 뒤에는 토큰 파일이 없다 - 뒤의 물음이 파일을 다시 읽으면 모두 모름이 된다
    Remove-Item -LiteralPath (Join-Path $TokenDir 'config\api-token') -ErrorAction SilentlyContinue
}
$api = "$Base/idle"
$after = Show-EngineState 6>&1 | Out-String
[pscustomobject]@{ rows = $out; before = $before.Trim(); after = $after.Trim() } | ConvertTo-Json -Compress -Depth 4
"""


def test_restart_counts_the_supervised_engines_chat_turns_like_the_shell(tmp_path, fake_api):
    """`restart-services.ps1` 의 `Get-EngineWork` · `Test-EngineBusy` 를 꺼내 가짜 API 에 돌린다 - 백엔드가 감독하는 엔진의 도는 차례 · 확인 못 한 차례 · 실패한
    물음은 다시 띄우기를 막고, `off` 는 셀 것이 없고, 감독하지 않는 엔진(`unowned` · 상태의 `managed` 가 null 인 따로 띄운 엔진)은 끊길 차례가 없다. 토큰 파일은 처음
    한 번만 읽고 `Show-EngineState` 는 그 머리만 쓴다 - 첫 물음 전에는 API 를 부르지 않고, 파일을 지운 뒤에도 같은 머리로 부른다."""
    base, seen = fake_api
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "api-token").write_text(RESTART_TOKEN + "\n", encoding="utf-8")
    harness = tmp_path / "restart-harness.ps1"
    harness.write_text(RESTART_HARNESS, encoding="utf-8-sig")
    env = {key: value for key, value in base_env().items() if key.upper() != "NABLA_API_TOKEN"}
    done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness), "-ScriptPath",
                           str(SCRIPTS / "restart-services.ps1"), "-Base", base, "-Names", ",".join(ENGINE_ANSWERS), "-TokenDir", str(tmp_path)],
                          env=env, capture_output=True, timeout=180, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-1500:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    rows = {row["name"]: (row["known"], row["turns"], row["unchecked"], row["busy"]) for row in result["rows"]}
    assert rows == {"two-turns": (True, 2, 0, True), "unchecked": (True, 0, 2, True), "silent": (True, 0, 1, True), "off": (True, 0, 0, False),
                    "unowned": (True, 0, 0, False), "idle": (True, 0, 0, False), "unreachable": (False, 0, 0, True), "no-list": (False, 0, 0, True),
                    "external-turns": (True, 0, 0, False)}
    assert "status not read" in result["before"] and result["after"].endswith("running (supervised by the backend, restarted with it)")
    assert {auth for _, auth in seen} == {"Bearer " + RESTART_TOKEN}
    # 판마다 상태를 먼저 묻고, 감독하는 엔진일 때만 차례를 묻는다 - 따로 띄운 엔진의 차례는 묻지도 않는다
    asked = [path for path, _ in seen]
    for name in ENGINE_ANSWERS:
        status_at = asked.index(f"/{name}/api/engine/status")
        threads = f"/{name}/api/engine/threads?active=1"
        assert (threads in asked) is (name not in EXTERNAL_ENGINES), name
        if threads in asked:
            assert status_at < asked.index(threads), name
    assert asked[-1] == "/idle/api/engine/status"                          # 다시 띄운 뒤의 상태 줄
