"""화면 시험(Playwright)을 제 서버에서 돌린다 - 빈 포트, 임시 데이터, 가짜 에이전트.

    python scripts/browser_tests.py chat.spec.js agent-hub.spec.js:120      고른 것
    python scripts/browser_tests.py --servers 6                             전부(PC 가 한가하면 30분 안팎)
    python scripts/browser_tests.py --again <앞의 결과 폴더>                 앞에서 실패한 것만, 한 번에 하나씩
    python scripts/browser_tests.py chat.spec.js -- --repeat-each=3         `--` 뒤는 Playwright 에 그대로 간다
    python scripts/browser_tests.py spend-approval.spec.js --env NABLA_SPEND_GATE=on      서버와 시험의 환경에 하나 더

먼저 `frontend` 에서 `npm run build` 를 한다. 저장소의 파이썬 환경으로 부른다(서버를 이 파이썬으로 띄운다).

`npx playwright test` 를 그냥 부르면 기본 주소가 사람이 켜 둔 Nabla(5173 · 8000)다. Run 을 누르는 시험이 그 사람의 데이터에 팀을 만들고 진짜
에이전트를 부를 수 있다. 여기서는 서버마다 새 데이터 뿌리와 빈 포트를 쓰고, 환경에서 `NABLA_*` 와 에이전트의 설정 · API 키를 걷고, OS 키링을 닫는다.
여기서 띄운 프로세스만 끈다.

- 서버 하나에 시험 하나씩이다. Run 을 누르는 시험은 그 서버의 데이터를 바꾼다. 빨리 끝내려면 `--servers` 를 늘린다.
- 지은 앱(`vite preview`)으로 돌린다. 앱의 소스를 직접 읽는 시험(`/src/`)만 개발 서버로 돌린다.
- 처음 켜는 화면의 시험(`first-run.spec.js`)은 설치본처럼 씨앗에서 시작한 빈 데이터 폴더와 새 홈 폴더의 서버에서 돌린다. 씨앗은 커밋된 `HEAD` 로 굽는다.
- 기다리는 시간을 늘려 둔다(`NABLA_E2E_PATIENT`). 바쁜 PC 에서는 화면 하나가 뜨는 데 기본값 5초가 모자란다. 제 시간을 적은 시험은 그대로다.
- 결과 폴더에 `summary.txt`, `failed.json`, 서버의 기록, 실패한 화면의 그림이 남는다. 서버의 데이터는 지운다(`--keep` 이면 남긴다).

종료 코드: 0 모두 통과, 1 실패가 있음, 2 돌리지 못함.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
TESTS = FRONTEND / "tests"
VITE = FRONTEND / "node_modules" / "vite" / "dist" / "vite" / "bin" / "vite.js"
PLAYWRIGHT = FRONTEND / "node_modules" / "@playwright" / "test" / "cli.js"
WINDOWS = os.name == "nt"

#: 여기서 빈 포트를 찾는다. 사람이 쓰는 Nabla(소스 서버 · 데스크톱 앱 · 엔진)의 포트는 이 안에 없다(tests/governance/test_browser_tests_runner.py)
PORTS = range(18100, 18800)
START_SECONDS = 240

#: 서버의 종류 - 지은 앱, 개발 서버, 설치본의 첫 실행
BUILT, SOURCE, FIRST_RUN = "built", "source", "first run"
FIRST_RUN_SPEC = "first-run.spec.js"
#: 이 셸에서 물려받지 않을 이름의 앞머리 - 시험이 진짜 데이터 뿌리나 진짜 모델, 이 PC 의 에이전트 설정을 만나지 않게
NOT_INHERITED = ("NABLA_", "NABLAENGINE_", "ANTHROPIC_", "CLAUDE", "CODEX_", "OPENAI_", "GEMINI_", "GOOGLE_")


class CannotRun(Exception):
    """시작하지 못한 까닭. 그대로 찍는 영어 문장이다."""


# ── 무엇을 어디서 돌리나 ─────────────────────────────────────────────────────

#: 페이지에서 앱의 소스를 읽는 글(`page.route('**/src/…')` 도) - 지은 앱에는 그 주소가 없다
READS_SOURCE = re.compile(r"""['"`](?:\*\*)?/src/|/@fs/|/@vite""")
DECLARATION = re.compile(r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:const|let|function\*?|class)\s+([A-Za-z_$][\w$]*)", re.M)
PICTURE_FOLDER = re.compile(r"process\.env\.(NABLA_[A-Z_]*(?:SCREENSHOTS|SHOTS|SHOT_DIR))\b")
IMPORTED = re.compile(r"import\s*\{([^}]*)\}\s*from\s*['\"]\.")


def helpers_that_read_source(tests: Path = TESTS) -> set[str]:
    """시험이 함께 쓰는 도우미 가운데 앱의 소스를 읽는 것의 이름 - 다른 도우미를 거쳐 읽는 것까지."""
    bodies: dict[str, list[str]] = {}
    for path in tests.rglob("*.js"):
        if path.name.endswith(".spec.js"):
            continue
        text = path.read_text("utf-8")
        found = list(DECLARATION.finditer(text))
        for here, after in zip(found, [*found[1:], None]):
            bodies.setdefault(here[1], []).append(text[here.end():after.start() if after else len(text)])
    names = {name for name, parts in bodies.items() if any(READS_SOURCE.search(part) for part in parts)}
    while names:
        uses = re.compile(r"(?<![\w$.])(?:" + "|".join(map(re.escape, sorted(names))) + r")(?![\w$])")
        more = {name for name, parts in bodies.items() if name not in names and any(uses.search(part) for part in parts)}
        if not more:
            break
        names |= more
    return names


def reads_source(spec: str, helpers: set[str]) -> bool:
    """시험 파일의 글이 앱의 소스를 읽는가 - 스스로든 가져다 쓴 도우미로든."""
    if READS_SOURCE.search(spec):
        return True
    imported = {part.split(" as ")[0].strip() for block in IMPORTED.findall(spec) for part in block.split(",")}
    return bool(imported & helpers)


def chosen_specs(asked: list[str], tests: Path = TESTS) -> list[str]:
    """`a.spec.js` · `tests/a.spec.js:12` 꼴을 `a.spec.js[:줄]` 로 맞춘다. 비었으면 그림을 찍는 것을 뺀 전부."""
    if not asked:
        return sorted(path.name for path in tests.glob("*.spec.js") if not path.name.endswith("-capture.spec.js"))
    out = []
    for item in asked:
        name, _, line = item.replace("\\", "/").rpartition("/")[2].partition(":")
        if not (tests / name).is_file() or not name.endswith(".spec.js") or (line and not line.isdigit()):
            raise CannotRun(f"no such browser test: {item} (they are the *.spec.js files in frontend/tests)")
        out.append(f"{name}:{line}" if line else name)
    return out


def is_free(port: int) -> bool:
    with socket.socket() as probe:
        if WINDOWS:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def free_ports(count: int, free=is_free) -> list[int]:
    """빈 포트 `count` 개. 같은 때 두 벌을 돌려도 덜 부딪히게, 번호가 이웃한 프로세스끼리 열여섯 자리 떨어져 찾기 시작한다."""
    start = os.getpid() * 16 % len(PORTS)
    order = [*PORTS[start:], *PORTS[:start]]
    found = [port for port in order if free(port)][:count]
    if len(found) < count:
        raise CannotRun(f"only {len(found)} free ports between {PORTS.start} and {PORTS.stop - 1}")
    return found


# ── 서버 하나 ────────────────────────────────────────────────────────────────

def clean_environment(environ=os.environ) -> dict[str, str]:
    """이 셸의 Nabla 설정, 에이전트의 설정과 API 키를 뺀 환경."""
    return {key: value for key, value in environ.items() if not key.upper().startswith(NOT_INHERITED) and not key.upper().endswith("_API_KEY")}


def start(command: list[str], cwd: Path, env: dict[str, str], log: Path) -> subprocess.Popen:
    with log.open("w", encoding="utf-8", errors="replace") as out:
        if WINDOWS:
            return subprocess.Popen(command, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        return subprocess.Popen(command, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)


def stop(process: subprocess.Popen) -> None:
    """여기서 띄운 프로세스 하나와 그 자식만 끝낸다."""
    if process.poll() is not None:
        return
    if WINDOWS:
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait(timeout=30)


class Server:
    """새 데이터 뿌리 위의 가짜 에이전트 서버와 화면 하나, 그리고 거기서 도는 시험 한 줄."""

    def __init__(self, number: int, api: int, web: int, out: Path, node: str, kind: str, extra: dict[str, str]) -> None:
        self.number, self.api, self.web, self.out, self.node, self.kind = number, api, web, out, node, kind
        self.place = out / f"server{number}"
        self.data = self.place / "data"
        self.env = clean_environment()
        self.env.update({
            "PYTHONUTF8": "1", "PYTHONPATH": str(ROOT), "NABLA_ROOT": str(self.data),
            "NABLA_API_BASE": f"http://127.0.0.1:{api}", "NABLA_API_PROXY": f"http://127.0.0.1:{api}",
            "NABLA_ALLOWED_ORIGINS": f"http://localhost:{web},http://127.0.0.1:{web}",
            "NABLA_MOCK": "1", "NABLA_USAGE_POLL": "0", "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring",
            "PATH": os.pathsep.join([str(Path(node).parent), self.env.get("PATH", "")]),
        })
        # Vite 는 한 폴더에서 같은 명령을 둘째로 띄우면 거절한다(command lock). 여기서는 서버마다 포트가 달라 함께 떠도 된다
        screen = [node, str(VITE), *([] if kind == SOURCE else ["preview"]), "--host", "127.0.0.1", "--port", str(web), "--strictPort", "--bypass-lock"]
        self.env.update(extra)
        self.processes = [
            start([sys.executable, *self.prepare()], ROOT, {**self.server_env, **extra}, out / f"api{number}.log"),
            start(screen, FRONTEND, self.env, out / f"web{number}.log"),
        ]
        self.servers = dict(zip((f"api{number}.log", f"web{number}.log"), self.processes))
        self.ended: list[str] = []

    def went_down(self) -> list[str]:
        """저절로 끝난 서버의 기록. 다른 실행이 포트를 먼저 잡으면 우리 것은 여기서 끝나고, 그 주소에서는 남의 서버가 대신 답한다."""
        return [name for name, process in self.servers.items() if process.poll() is not None]

    def prepare(self) -> list[str]:
        """데이터 폴더를 채우고, 서버를 띄우는 인자를 돌려준다(`server_env` 는 그 서버만의 환경이다)."""
        if self.kind == FIRST_RUN:
            seed, home = self.place / "seed", self.place / "home"
            built = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_seed.py"), "--out", str(seed)], cwd=ROOT, env=self.env,
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
            if built.returncode:
                raise CannotRun(f"the seed for {FIRST_RUN_SPEC} could not be built: {(built.stderr or built.stdout).strip()[-600:]}")
            places = {"HOME": home, "USERPROFILE": home, "APPDATA": home / "AppData" / "Roaming", "LOCALAPPDATA": home / "AppData" / "Local"}
            for place in places.values():
                place.mkdir(parents=True, exist_ok=True)
            # 홈도 새것이다 - 이 PC 에 깐 CLI 는 찾되 그 로그인과 설정은 읽지도 고치지도 않는다
            self.server_env = {**self.env, **{key: str(place) for key, place in places.items()}, "NABLA_SEED_DIR": str(seed),
                               "NABLA_CLI_HOME": str(self.data / ".cli-home")}
            names = ",".join(sorted(key for key in self.server_env if key.startswith("NABLA_")))
            return ["-m", "backend.serve", "--port", str(self.api), "--nabla-names", names]
        for name in ("registry", "structures"):
            shutil.copytree(ROOT / name, self.data / name)
        # 가짜 에이전트는 일을 하지 않는다. PC 가 바쁘면 서버가 새 실행을 429 로 거절하므로 그 문을 끈다(backend/system_load.py)
        self.server_env = {**self.env, "NABLA_MOCK_DELAY": "0.4", "NABLA_LOAD_GATE": "off", "DEEPSEEK_API_KEY": "synthetic-fixture-key"}
        return ["-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(self.api)]

    def wait(self) -> None:
        deadline = time.monotonic() + START_SECONDS
        for url, log in ((f"http://127.0.0.1:{self.api}/health", "api"), (f"http://127.0.0.1:{self.web}/", "web")):
            while True:
                try:
                    with urllib.request.urlopen(url, timeout=5) as answer:
                        if answer.status == 200:
                            break
                except OSError:
                    pass
                if any(process.poll() is not None for process in self.processes) or time.monotonic() > deadline:
                    raise CannotRun(f"server {self.number} did not start, see {self.out / f'{log}{self.number}.log'}")
                time.sleep(0.5)
        if down := self.went_down():
            raise CannotRun(f"server {self.number} did not start, see {self.out / down[0]}")

    def run(self, arguments: list[str], pictures: Path | None) -> subprocess.Popen:
        env = {**self.env, "NABLA_BASE_URL": f"http://127.0.0.1:{self.web}", "NABLA_API_URL": f"http://127.0.0.1:{self.api}",
               "NABLA_E2E_EMPTY_ROOT" if self.kind == FIRST_RUN else "NABLA_MOCK_E2E": "1", "NABLA_E2E_PATIENT": "1", "NABLA_PYTHON": sys.executable,
               "PLAYWRIGHT_JSON_OUTPUT_NAME": str(self.out / f"result{self.number}.json")}
        if pictures:                          # 그림을 남기는 시험은 저마다 제 변수가 폴더를 가리킬 때만 남긴다
            wanted = {name for path in TESTS.glob("*.js") for name in PICTURE_FOLDER.findall(path.read_text("utf-8"))}
            env.update(dict.fromkeys(wanted, str(pictures)))
        process = start([self.node, str(PLAYWRIGHT), "test", *arguments, "--workers=1", "--reporter=list,json",
                         f"--output={self.out / f'pictures{self.number}'}"], FRONTEND, env, self.out / f"tests{self.number}.log")
        self.processes.insert(0, process)
        return process

    def close(self) -> None:
        for process in self.processes:
            stop(process)


# ── 결과 ─────────────────────────────────────────────────────────────────────

def results(suite: dict, titles: tuple[str, ...] = ()) -> list[dict]:
    """Playwright 의 JSON 보고 한 가지에서 시험마다 한 줄."""
    out = []
    for spec in suite.get("specs", []):
        for test in spec["tests"]:
            last = test["results"][-1] if test["results"] else {}
            errors = [error.get("message", "") for error in last.get("errors", [])]
            out.append({"at": f"{spec['file']}:{spec['line']}", "title": " > ".join([*titles, spec["title"]]), "status": test["status"],
                        "error": (errors or [""])[0][:900]})
    for child in suite.get("suites", []):
        named = child.get("title") and child["title"] != child.get("file")
        out += results(child, (*titles, child["title"]) if named else titles)
    return out


def report(out: Path, servers: list[Server], seconds: float) -> int:
    found, trouble = [], []
    for server in servers:
        path, log = out / f"result{server.number}.json", out / f"tests{server.number}.log"
        trouble += [f"server {server.number} went down before its tests were over, see {out / name}" for name in server.ended]
        if not path.is_file():
            trouble.append(f"no result from server {server.number}, see {log}")
            continue
        told = json.loads(path.read_text("utf-8"))
        for suite in told["suites"]:
            found += results(suite)
        if told.get("errors"):                # 준비에서 멈추면 보고는 오지만 시험이 하나도 없다
            trouble.append(f"server {server.number} stopped outside a test, see {log}: {told['errors'][0].get('message', '').splitlines()[0]}")
    failed = [row for row in found if row["status"] == "unexpected"]
    counts = {name: sum(row["status"] == name for row in found) for name in ("expected", "unexpected", "flaky", "skipped")}
    lines = [f"{counts['expected']} passed, {counts['unexpected']} failed, {counts['flaky']} passed on a second try, "
             f"{counts['skipped']} skipped in {seconds:.0f}s"]
    lines += trouble
    lines += [f"FAILED {row['at']} | {row['title']} | {row['error'].splitlines()[0] if row['error'] else ''}" for row in failed]
    lines += [f"SECOND TRY {row['at']} | {row['title']}" for row in found if row["status"] == "flaky"]
    (out / "failed.json").write_text(json.dumps(failed, ensure_ascii=False, indent=1), "utf-8")
    (out / "summary.txt").write_text("\n".join(lines) + "\n", "utf-8")
    print("\n".join(lines))
    print(f"results: {out}")
    return 1 if failed or trouble or not found else 0


def plan_of(specs: list[str], servers: int, helpers: set[str], tests: Path = TESTS) -> list[tuple[str, list[str]]]:
    """서버마다 (종류, 거기서 돌 시험). 개발 서버는 화면마다 훨씬 오래 걸려 파일의 수보다 넉넉하게 준다. 첫 실행의 시험은 늘 제 서버 하나다."""
    chosen: dict[str, list[str]] = {BUILT: [], SOURCE: [], FIRST_RUN: []}
    for spec in specs:
        name = spec.partition(":")[0]
        chosen[FIRST_RUN if name == FIRST_RUN_SPEC else SOURCE if reads_source((tests / name).read_text("utf-8"), helpers) else BUILT].append(spec)
    servers = min(servers, len(chosen[BUILT]) + len(chosen[SOURCE]))
    dev = 0 if not chosen[SOURCE] else servers if not chosen[BUILT] else max(1, round(servers / 4))
    counts = {BUILT: max(1, servers - dev) if chosen[BUILT] else 0, SOURCE: dev, FIRST_RUN: min(1, len(chosen[FIRST_RUN]))}
    return [(kind, [f"tests/{spec}" for spec in chosen[kind]] + ([f"--shard={part}/{count}"] if count > 1 else []))
            for kind, count in counts.items() for part in range(1, count + 1)]


def check_tools() -> str:
    node = shutil.which("node")
    if not node:
        raise CannotRun("node is not on the PATH")
    if not VITE.is_file() or not PLAYWRIGHT.is_file():
        raise CannotRun("the packages of the screen are missing: run `npm ci` in frontend")
    probe = subprocess.run([sys.executable, "-c", "import fastapi, uvicorn"], capture_output=True, check=False)
    if probe.returncode:
        raise CannotRun(f"{sys.executable} cannot start the server: use the Python environment of the repository")
    return node


def run(options: argparse.Namespace) -> int:
    node = check_tools()
    asked, servers = options.specs, options.servers
    if options.again:
        asked, servers = sorted({row["at"] for row in json.loads((options.again / "failed.json").read_text("utf-8"))}), 1
        if not asked:
            print("nothing failed last time")
            return 0
    specs = chosen_specs(asked)
    if not options.pictures and any("-capture.spec.js" in spec for spec in specs):
        raise CannotRun("the *-capture tests only make pictures: say where with --pictures FOLDER")
    plan = plan_of(specs, servers or 4, helpers_that_read_source())
    if any(kind != SOURCE for kind, _ in plan) and not (FRONTEND / "dist" / "index.html").is_file():
        raise CannotRun("build the screen first: run `npm run build` in frontend")

    if options.out:
        out = options.out.resolve()
        if out.exists() and any(out.iterdir()):
            raise CannotRun(f"{out} is not empty")
        out.mkdir(parents=True, exist_ok=True)
    else:
        out = Path(tempfile.mkdtemp(prefix="nabla-browser-tests-"))
    if options.pictures:
        options.pictures.mkdir(parents=True, exist_ok=True)
    ports = free_ports(2 * len(plan))
    began, open_servers = time.monotonic(), []
    try:
        for number, (kind, _) in enumerate(plan, 1):
            open_servers.append(Server(number, ports[2 * number - 2], ports[2 * number - 1], out, node, kind, dict(options.env)))
        for server in open_servers:
            server.wait()
        print(f"{len(plan)} servers up after {time.monotonic() - began:.0f}s ({', '.join(kind for kind, _ in plan)})", flush=True)
        runs = [server.run([*arguments, *options.playwright], options.pictures and options.pictures.resolve())
                for server, (_, arguments) in zip(open_servers, plan)]
        for process in runs:
            try:
                process.wait(timeout=max(1.0, options.limit * 60 - (time.monotonic() - began)))
            except subprocess.TimeoutExpired:
                print(f"stopped after {options.limit} minutes")
                break
    finally:
        for server in open_servers:
            server.ended = server.went_down()
        for server in open_servers:
            server.close()
        if not options.keep:
            for server in open_servers:
                shutil.rmtree(server.place, ignore_errors=True)
    return report(out, open_servers, time.monotonic() - began)


def pair(text: str) -> tuple[str, str]:
    name, equals, value = text.partition("=")
    if not name or not equals:
        raise argparse.ArgumentTypeError(f"{text!r} is not NAME=VALUE")
    return name, value


def parse(argv: list[str]) -> argparse.Namespace:
    cut = argv.index("--") if "--" in argv else len(argv)
    parser = argparse.ArgumentParser(prog="browser_tests.py", description="Run the browser tests on mock servers of their own.",
                                     epilog="Everything after -- goes to Playwright, such as --repeat-each=3 or --trace on.")
    parser.add_argument("specs", nargs="*", metavar="NAME.spec.js[:LINE]", help="files in frontend/tests (default: all of them)")
    parser.add_argument("--servers", type=int, default=0, metavar="N", help="how many run side by side (default: up to 4)")
    parser.add_argument("--again", type=Path, metavar="FOLDER", help="only what failed in that result folder, one at a time")
    parser.add_argument("--out", type=Path, metavar="FOLDER", help="an empty folder for the results (default: a new temporary one)")
    parser.add_argument("--pictures", type=Path, metavar="FOLDER", help="where the tests that make pictures put them")
    parser.add_argument("--env", type=pair, action="append", default=[], metavar="NAME=VALUE", help="one more variable for the servers and the tests")
    parser.add_argument("--limit", type=float, default=110, metavar="MINUTES", help="stop after this long (default: 110)")
    parser.add_argument("--keep", action="store_true", help="keep the data folders of the servers")
    options = parser.parse_args(argv[:cut])
    options.playwright = argv[cut + 1:]
    return options


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        return run(parse(sys.argv[1:] if argv is None else argv))
    except CannotRun as problem:
        print(f"browser_tests: {problem}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
