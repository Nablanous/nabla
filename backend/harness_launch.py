"""ACP 하네스를 띄우는 법(D880) - 채팅 엔진에는 이 파일이 문이고(저장된 키를 그 하네스 프로세스에만 넘기고, 돌릴 수 있는 Node 로 시작한다), 팀의 어댑터는 아래 함수들을 부른다.

    python -I <이 파일의 절대 경로> --root <NABLA_ROOT> [--node <엔진의 node>] dsh [--patch <파일>] [--agent <파일>]

- **격리 모드(-I)로 뜬다** - 엔진은 하네스를 에이전트의 작업 폴더에서 띄우므로 현재 폴더 · 스크립트 폴더 · `PYTHON*` 환경 변수 · 사용자 site-packages 를 보지
  않는다. 이 파일은 Nabla 의 뿌리(이 파일에서 한 단계 위)를 경로 맨 앞에 박은 뒤 `backend` 를 부른다(`backend/mcp/engine_launch.py` 와 같다).
- **아는 하네스만 띄운다.** 프로그램과 인자는 `harness_acp.HARNESSES` 의 것이고 부르는 쪽이 고르지 못한다. 덧붙일 수 있는 것은 둘이다. `--patch` 는 대화
  기록의 자리를 바꾸거나 끄는 항목만 받는다(모델 확인이 빈 대화를 남기지 않게 엔진이 쓴다). `--agent` 는 이 프로세스가 맡을 Nabla 에이전트의 파일이다 - 띄우개는
  읽지 않고 경로만 넘기며, 그 안의 지침과 읽기 전용은 권한을 거는 플러그인이 건다. 늘 넘긴다: 에이전트가 없으면 `none` 이라, 빠뜨린 것과 없는 것이 갈린다.
- **권한은 띄울 때마다 다시 건다**(`access`). 엔진이 준 단을 이 프로세스의 모든 대화에 거는 설정을 늘 맨 뒤에 붙인다 - 대화의 기록에 남은 옛 권한과 사람의 하네스
  설정이 그보다 앞서지 못한다. 엔진이 단을 주지 않았거나 모르는 값이면 가장 좁은 단이다.
- **키는 자식의 환경에만 있다.** 값을 찍지 않고 인자 · 파일에 싣지 않는다. Nabla 의 키를 넘길 때는 물려받은 접속 주소와 `NODE_OPTIONS` 를 뺀다.
- **Nabla 의 도구는 MCP 로만 닿는다.** 엔진은 ACP 에이전트의 환경에 제 도구를 터미널로 부르는 열쇠(`NABLAENGINE_ACP_MCP_*`)를 싣는다. 하네스의 명령이 그 열쇠를 보면
  늘 묻기로 한 도구(PR 병합 등)를 묻지 않고 부른다(2026-12-28 실측). 그래서 넘기지 않는다.
- **하네스는 Nabla 의 빈 폴더에서 뜬다**(`start_folder`). 뜬 폴더의 `.env` 를 하네스가 제 환경에 더하고, 사람의 설정에 있는 서버(`npx …`)가 그 폴더의 파일을 먼저 찾는다.
  작업 폴더에서 띄우면 받아 온 프로젝트나 편집만 허락한 채팅이 적은 파일이 샌드박스 밖에서 프로그램을 돌린다(2026-12-28 실측). 대화의 작업 폴더는 엔진이 ACP 로 따로 말한다.
- **stdout 은 프로토콜의 것이다.** 이 파일은 stdout 에 아무것도 쓰지 않는다. 못 띄우면 `nabla: <까닭 한 줄>` 을 stderr 에 쓰고 끝난다. 엔진은 그 줄을 Chat 에 그대로
  보인다(`nablaHarness.ts`). 끝난 값이 2 면 사람이 무엇을 해야 하는 것이라 엔진이 다시 띄우지 않고, 3 이면 다시 띄워 볼 만한 것이다.
- **하네스가 남지 않는다.** Windows 에서는 자신을 kill-on-close Job 에 넣어 이 프로세스가 끝나면 하네스와 그 자식도 끝난다. 그 밖에서는 이 프로세스가 곧
  하네스가 된다(`execve`).
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Mapping, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    # -I 는 스크립트 폴더도 현재 폴더도 경로에 넣지 않는다 - 작업 폴더의 `backend` 가 아니라 Nabla 의 것을 부르게 뿌리를 맨 앞에 둔다
    sys.path.insert(0, str(ROOT))

from backend import _winexec, _winjob, harness_acp, hostpath  # noqa: E402
from backend.harness_acp import AcpHarness, LaunchProblem  # noqa: E402

_PATCH_MAX = 16_384
NO_AGENT = "none"
#: 이 프로세스가 채팅이 아니라 팀의 한 걸음이라는 말 - 걸음의 설정(`team_settings`)과 함께 와야 플러그인이 뜬다
TEAM = "team"
#: 엔진의 도구를 터미널로 부르는 열쇠와 주소의 이름 앞머리(`packages/provider-acp` 의 `acpMcpContext`)
_TERMINAL_TOOLS = "NABLAENGINE_ACP_MCP"
REFUSED, TRY_AGAIN = 2, 3
NOT_INSTALLED = "{name} isn't installed on this computer. Install it in Agent Hub › Providers."


def _arguments(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="nabla harness", add_help=False, allow_abbrev=False)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--node", type=Path)
    parser.add_argument("harness", choices=sorted(harness_acp.HARNESSES))
    parser.add_argument("--patch", type=Path)
    parser.add_argument("--agent", type=Path)
    return parser.parse_args(argv)


def checked_patch(harness: AcpHarness, path: Path) -> str:
    """엔진이 넘긴 설정 덧댐 - 표에 적힌 항목만 든 JSON 이어야 한다. 접속 주소나 도구를 바꾸는 덧댐이 Nabla 의 키와 함께 뜨지 않게 한다."""
    problem = LaunchProblem(f"Nabla did not start {harness.name} because its launch settings were not the expected ones.")
    try:
        with open(path, "rb") as handle:
            raw = handle.read(_PATCH_MAX + 1)
        rows = json.loads(raw.decode("utf-8")) if len(raw) <= _PATCH_MAX else None
    except (OSError, ValueError, RecursionError):
        raise problem from None
    if not path.is_absolute() or not isinstance(rows, list) or not rows:
        raise problem
    for row in rows:
        config = row.get("config", {}) if isinstance(row, dict) else None
        if (not isinstance(row, dict) or row.get("id") not in harness.patch_ids or not set(row) <= {"id", "config", "disabled"}
                or not isinstance(config, dict) or not set(config) <= {"root"}):
            raise problem
    return str(path)


def agent_environment(harness: AcpHarness, path: Optional[Path]) -> dict[str, str]:
    """이 프로세스가 맡을 에이전트를 하네스의 플러그인에 알리는 환경 - 없으면 `none` 이라고 말한다. 에이전트를 걸 줄 모르는 하네스는 지침 없이 뜨지 않는다."""
    if path is None:
        return {harness.agent_env: NO_AGENT} if harness.agent_env else {}
    if not harness.agent_env or not path.is_absolute():
        raise LaunchProblem(f"Nabla could not give {harness.name} this agent's instructions.")
    return {harness.agent_env: str(path)}


def find(harness: AcpHarness) -> str:
    """PATH 의 그 명령. 엔진이 뜬 뒤에 깐 것은 엔진의 PATH 에 없을 수 있어, 없을 때만 저장된 PATH 를 다시 읽는다(`hostpath.refresh_path`)."""
    found = harness_acp.which(harness.command)
    if found is None:
        before = os.environ.get(hostpath.PATH_REFRESH_ENV)
        os.environ[hostpath.PATH_REFRESH_ENV] = "1"
        try:
            hostpath.refresh_path()
        finally:
            if before is None:
                del os.environ[hostpath.PATH_REFRESH_ENV]
            else:
                os.environ[hostpath.PATH_REFRESH_ENV] = before
        found = harness_acp.which(harness.command)
    if found is None:
        raise LaunchProblem(NOT_INSTALLED.format(name=harness.name))
    return found


def program(harness: AcpHarness, found: str, node: str, *, team: bool = False) -> list[str]:
    """깔린 하네스를 셸 없이 부르는 argv 의 앞부분 - 고른 `node` 와 그 npm 패키지의 스크립트다. 명령을 그대로 부르면 PATH 의 `node` 로 뜨고, Windows 의
    `.cmd` 는 cmd.exe 를 거친다."""
    script = harness_acp.script_of(harness, found, node)
    if script is None:
        raise LaunchProblem(f"The {harness.command} command on this computer isn't the {harness.package} package. Install {harness.name} with npm.")
    if why := harness_acp.version_refusal(harness, script, team=team):
        raise LaunchProblem(why)
    return [node, str(script)]


def access(harness: AcpHarness) -> list[str]:
    """권한 단을 거는 설정을 붙이는 인자 - 뒤에 온 설정이 이기므로 맨 뒤에 둔다. 그 파일이 없으면 하네스가 스스로 뜨지 않는다."""
    return ["--patch", str(harness.access_patch)] if harness.access_patch else []


#: 팀의 한 걸음이 쓰는 폴더의 이름 앞머리와, 어느 프로세스의 것인지 적은 파일
_STEP, _OWNER = "nabla-harness-", "owner.json"


def step_folder() -> Path:
    """팀의 한 걸음만 쓰는 폴더 - 하네스의 홈과 걸음이 읽은 것이 든다. 걸음이 끝나면 부른 쪽이 지운다. 그 전에 이 프로세스가 죽으면 남으므로 누구의 것인지 적는다."""
    from backend import procinfo

    folder = Path(tempfile.mkdtemp(prefix=_STEP))
    (folder / _OWNER).write_text(json.dumps(procinfo.self_identity("step")), encoding="utf-8")
    return folder


def drop_step(folder: Path) -> None:
    """걸음의 폴더를 지운다. 하네스는 대화의 폴더를 작업 폴더의 이름으로 짓고 한글 한 자를 다섯 자로 적으므로 그 안의 경로가 Windows 의 259자를 넘기도 한다. 다 지우지 못했으면 누구의 것인지
    적은 파일을 남긴다 - 그것까지 지우면 다음에 뜬 Nabla(`sweep_left`)도 손대지 못한다."""
    from backend.executor.adapters import isolation

    try:
        for entry in list(folder.iterdir()):
            if entry.name != _OWNER:
                isolation.erase(entry)
        if {entry.name for entry in folder.iterdir()} <= {_OWNER}:
            isolation.erase(folder)
    except OSError:
        pass


def sweep_left() -> None:
    """앞서 죽은 Nabla 가 남긴 걸음의 폴더를 지운다. 적힌 프로세스가 죽은 것이 분명할 때만이다 - 한 데이터 폴더로 서버와 CLI 가 함께 돌고, 임시 폴더는 다른 Nabla 도 쓴다."""
    from backend import procinfo

    for folder in Path(tempfile.gettempdir()).glob(f"{_STEP}*"):
        try:
            seen = os.lstat(folder)
            if not stat.S_ISDIR(seen.st_mode) or (os.name != "nt" and seen.st_uid != os.getuid()):
                continue
            owner = json.loads((folder / _OWNER).read_text(encoding="utf-8"))
            gone = procinfo.alive(owner["pid"], owner["started_at"], owner["platform"]) is False
        except (OSError, ValueError, TypeError, KeyError):
            continue                                     # 누구의 것인지 모르면 그대로 둔다
        if gone:
            drop_step(folder)


def team_command(harness: AcpHarness, step: harness_acp.TeamStep, folder: Path, environ: Mapping[str, str]) -> list[str]:
    """팀의 한 걸음을 띄우는 argv - 걸 것을 적은 덧댐을 `folder` 에 두고 권한을 거는 설정 뒤에 붙인다. 이 서버의 PATH 와 엔진의 Node 를 쓴다."""
    found = harness_acp.which(harness.command)
    if found is None:
        raise LaunchProblem(NOT_INSTALLED.format(name=harness.name))
    command = program(harness, found, harness_acp.pick_node(harness, harness_acp.engine_node(), environ), team=True)
    settings = folder / "step.json"
    settings.write_text(json.dumps(harness.team(step)), encoding="utf-8")
    return [*command, *harness.args, *access(harness), "--patch", str(settings)]


def team_environment(harness: AcpHarness, permission: str, key: str, environ: Mapping[str, str]) -> dict[str, str]:
    """그 걸음의 환경 - 권한 단과, 중계에서만 통하는 열쇠를 싣는다. 하네스가 부르는 주소를 바꾸는 이름과, 하네스가 제 설정으로 읽는 이름은 뺀다(읽어도 되는 폴더를 더하는 이름도
    있다). 모르는 권한이면 가장 좁은 단이다."""
    dropped = {name.upper() for name in (*harness.drop_env, harness.key, harness.access_env, harness.agent_env)}

    def passes(name: str) -> bool:
        own = bool(harness.own_env) and name.startswith(harness.own_env) and name not in harness.kept_env
        return not own and name not in dropped and not name.startswith(_TERMINAL_TOOLS)

    env = {name: text for name, text in environ.items() if passes(name.upper())}
    level = {"plan": 0, "edits": 1, "full": 2}.get(permission, 0)
    return {**env, harness.key: key, harness.access_env: harness.access_levels[level], harness.agent_env: TEAM}


def child_environment(harness: AcpHarness, root: Path, environ: Mapping[str, str]) -> dict[str, str]:
    """하네스가 받는 환경 - 엔진이 준 것에서 도구를 터미널로 부르는 열쇠를 빼고, 권한 단과 키 하나를 더한다. 키는 이미 그 이름이 있으면(엔진의 환경 설정에 사람이 적었다) 그대로 둔다."""
    env = {name: text for name, text in environ.items() if not name.upper().startswith(_TERMINAL_TOOLS)}
    if harness.access_levels and env.get(harness.access_env) not in harness.access_levels:
        env[harness.access_env] = harness.access_levels[0]
    if harness.key is None or env.get(harness.key):
        return env
    value = harness_acp.read_key(harness, root)
    if value is None:
        return env                               # 하네스 자신의 로그인으로 돈다. 그것도 없으면 하네스가 첫 말에 그렇게 답한다
    dropped = {name.upper() for name in harness.drop_env}
    env = {name: text for name, text in env.items() if name.upper() not in dropped}
    env[harness.key] = value
    return env


def start_folder(harness: AcpHarness, root: Path) -> Path:
    """하네스가 뜨는 빈 폴더 `<데이터 뿌리>/config/harness/run` - 이어진 앱이 뜨는 `config/apps/run` 과 같은 뜻의, 하네스만의 것이다."""
    folder = root.absolute() / "config" / "harness" / "run"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise LaunchProblem(f"Nabla could not make the folder that {harness.name} starts in. Try again.", again=True) from None
    return folder


def run(argv: list[str], env: dict[str, str], folder: Path) -> int:
    if os.name != "nt":
        os.chdir(folder)
        os.execve(argv[0], argv, env)            # 돌아오지 않는다 - 신호와 표준 입출력이 하네스의 것이 된다
    _winjob.install()
    child = subprocess.Popen(argv, env=env, cwd=folder, stdin=0, stdout=1, stderr=2, creationflags=_winexec.NO_WINDOW)
    while True:
        try:
            return child.wait()
        except KeyboardInterrupt:                # 콘솔의 Ctrl+C 는 자식도 받는다 - 자식이 끝낼 때까지 기다린다
            continue


def main(argv: Optional[Sequence[str]] = None) -> int:
    options = _arguments(sys.argv[1:] if argv is None else argv)
    harness = harness_acp.HARNESSES[options.harness]
    try:
        patch = ["--patch", checked_patch(harness, options.patch)] if options.patch is not None else []
        found = find(harness)
        node = harness_acp.pick_node(harness, options.node, os.environ)
        command = [*program(harness, found, node), *harness.args, *patch, *access(harness)]
        env = {**child_environment(harness, options.root, os.environ), **agent_environment(harness, options.agent)}
        folder = start_folder(harness, options.root)
    except LaunchProblem as problem:
        print(f"nabla: {problem}", file=sys.stderr, flush=True)
        return TRY_AGAIN if problem.again else REFUSED
    return run(command, env, folder)


if __name__ == "__main__":
    # -I 의 Windows 는 stderr 를 콘솔의 코드 페이지로 쓴다 - 엔진은 UTF-8 로 읽으므로 까닭의 `›` 가 깨진다
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
