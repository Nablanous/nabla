"""OpenCode 를 띄우기 직전의 인자와 환경을 깔린 판의 말로 옮기는 한 자리.

1.x(npm `opencode-ai`)와 2.x(npm `@opencode/cli`, 2026-09-11 부터)는 같은 이름 `opencode` 로 깔리지만 하위 명령과 플래그가 다르다. 카탈로그 · 로스터 · Studio 가 적어 둔
인자는 1.x 의 말로 그대로 두고 여기서 판을 보고 옮긴다 - 사람이 판을 올리거나 되돌려도 저장한 것을 고칠 일이 없다. 판을 모르면 적힌 그대로 띄운다.

2.x 는 일을 계정마다 하나뿐인 배경 서버(`opencode serve --service`)에 맡긴다. 거의 모든 명령이 그 서버를 띄우고, 명령이 끝나도 서버는 남는다. Nabla 가 띄우면 셋이 잘못된다
(2.6.7, 2026-12-27 실측):

- 서버는 처음 띄운 쪽의 환경을 쥔다. Nabla 의 환경에는 API 키가 없어서(`cli_common.clean_env`), 그 뒤로 사람이 자기 셸에서 부른 `opencode` 도 키 없이 돈다. `opencode models`
  (로그인 확인) 한 번이면 그렇게 된다.
- Nabla 가 명령을 끝내도 서버가 하던 일을 이어 간다 - `Stop` 이 멈추지 못한다.
- 홈이 다른 실행(격리)이 서버를 띄우면 그 포트를 쥐어, 사람의 `opencode` 가 시작하지 못한다.

그래서 Nabla 가 띄우는 명령에는 그 명령만의 서버로 돌리는 `--standalone` 을 붙인다. 로그인과 대화는 같은 데이터베이스에 남아 사람의 서버도 바로 안다(같은 날 실측).
그 서버는 예약 기능(automation)을 끄고 띄운다. 예약한 일은 데이터베이스를 연 서버 가운데 먼저 온 하나가 맡아 돌려서, 켜 두면 사람이 예약해 둔 일이 Nabla 의 실행 안에서 시작되고
그 실행과 함께 끊긴다. 끄면 그 일은 그대로 남아 사람의 서버를 기다린다(같은 날 실측). 사람이 여는 터미널(`backend/terminal/api.py`)만 사람의 설정 그대로다.
`acp` 는 이 표지를 받지 않는다 - 사람의 홈에서 도는 ACP 실행만 배경 서버를 쓴다.

격리 실행(D721)의 로그인도 여기서 갈린다. 1.x 는 격리 홈에 이은 `auth.json` 을 읽고, 2.x 는 데이터베이스에만 있는 로그인을 사람의 것 그대로 읽는다(`isolation._opencode_sign_in`).
그 데이터베이스를 여는 것은 그 실행만의 서버뿐이다. 남아서 도는 서버는 사람이 하다 만 대화까지 이어받으므로(같은 판의 소스) `acp` 에는 주지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import queue
import re
import secrets
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence

from backend import harness_capabilities

#: 어느 명령에나 `--standalone` 이 붙는 첫 판(2026-10-27 의 변경 기록)
_STANDALONE = (2, 2, 0)
#: `--standalone` 을 받는 명령과 그 이름의 낱말 수(2.6.7 의 도움말). 여기 없는 것(`acp` · `serve` · `service` · `upgrade` …)에는 붙이지 않는다
_COMMANDS = {"run": 1, "models": 1, "stats": 1, "session": 2, "debug": 2, "mcp": 2, "auth": 2, "plugin": 2}
#: 2.x 에서 없어진 `--pure`(밖에서 온 플러그인 없이)와 같은 일을 하는 정책 - 내장 제공자는 그대로 돈다
_NO_PLUGINS = {"action": "plugin.use", "resource": "*", "effect": "deny"}
#: 2.x 의 `models` 는 부를 때마다 사람의 MCP 서버를 모두 띄운다(2.6.7 실측). 로그인 확인은 몇 분마다 도니 서버를 끄고 묻는다 - 목록은 같다
_NO_SERVERS = {"action": "mcp.use", "resource": "*", "effect": "deny"}
#: 격리 실행의 스킬 차단. 1.x 의 스위치(`OPENCODE_DISABLE_EXTERNAL_SKILLS`)를 2.x 는 몰라서 `~/.agents/skills` 의 이름과 설명이 모델에게 갔다(2.6.7 실측)
_NO_SKILLS = {"action": "skill.use", "resource": "*", "effect": "deny"}
#: `run --archived` 를 받는 첫 판(2.2.6 의 변경 기록) - 격리 실행의 대화가 사람의 대화 목록에 서지 않는다
_ARCHIVED = (2, 2, 6)

#: 전역 설정 폴더에서 OpenCode 가 읽는 파일 - 뒤의 것이 앞의 것을 덮는다. 2.x 의 공식 문서는 `opencode.jsonc` 를 만들라고 한다
SETTINGS_FILES = ("config.json", "opencode.json", "opencode.jsonc")
_COMMENT = re.compile(r'("(?:[^"\\]|\\.)*")|//[^\n]*|/\*.*?\*/', re.S)
_END_COMMA = re.compile(r'("(?:[^"\\]|\\.)*")|,(?=\s*[}\]])', re.S)

_CONTENT = "OPENCODE_CONFIG_CONTENT"

NEEDS_MODEL = "Choose a model for this agent, because OpenCode 2 can't set an effort without one."
UNREADABLE = "Nabla couldn't read OPENCODE_CONFIG_CONTENT, so it can't keep OpenCode's plugins out of this run."
BROKEN = "Fix {name} in OpenCode's settings folder, because Nabla can't read it as JSON."


class NeedsModel(ValueError):
    """강도는 골랐는데 모델은 고르지 않았다 - 2.x 는 강도를 모델 이름에 붙여 받는다(`제공자/모델#강도`). 글이 화면에 그대로 간다."""


class BrokenSettings(ValueError):
    """사람의 설정 파일을 읽지 못한다 - 바깥 모델을 막아 두었는지 알 수 없으니 격리 실행은 시작하지 않는다. 글이 화면에 그대로 간다."""


def is_opencode(command: object) -> bool:
    name = re.split(r"[\\/]", str(command or ""))[-1].lower()
    return re.sub(r"\.(exe|cmd|bat|ps1)$", "", name) == "opencode"


def parse_settings(text: str) -> Any:
    """OpenCode 의 설정 글. 어느 파일이든 주석과 끝 쉼표가 들 수 있다(JSONC). 글자열 안의 `//` 와 쉼표는 그대로 둔다. 그러고도 JSON 이 아니면 ValueError."""
    bare = _COMMENT.sub(lambda found: found[1] or " ", text.removeprefix("\ufeff"))
    return json.loads(_END_COMMA.sub(lambda found: found[1] or "", bare))


def read_settings(path: Path) -> Optional[dict]:
    """설정 파일 하나. 파일이 없으면 None, 0 바이트면 빈 설정이다(OpenCode 도 그렇게 받는다). JSON 객체로 읽지 못하면 BrokenSettings: 1.19.6 은 그때 시작하지 않지만,
    2.6.7 은 그 파일을 말없이 건너뛰고 OpenCode 의 바깥 무료 모델을 내놓는다(2026-12-27 실측)."""
    try:
        text = path.read_text(encoding="utf-8-sig")          # Windows PowerShell 이 쓴 파일은 앞에 BOM 이 있다
        data = parse_settings(text) if text else {}
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError) as exc:
        raise BrokenSettings(BROKEN.format(name=path.name)) from exc
    if not isinstance(data, dict):
        raise BrokenSettings(BROKEN.format(name=path.name))
    return data


def version(command: Optional[str]) -> Optional[tuple[int, int, int]]:
    """깔린 판(`--version` - 배경 서버를 띄우지 않는다). 못 읽으면 None. 처음 한 번은 프로그램을 띄우므로 블로킹이다."""
    found = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", harness_capabilities.current_version(command) or "")
    return (int(found[1]), int(found[2]), int(found[3] or 0)) if found else None


def is_second(command: Optional[str]) -> bool:
    """깔린 것이 2.x 인가."""
    return (version(command) or (0,)) >= (2,)


def _run_words(args: list[str]) -> list[str]:
    """`run` 의 인자에서 2.x 가 모르는 `--pure` 를 빼고 `--variant` 를 모델 이름에 붙인다. 모델 묶음은 프롬프트 뒤에 오기도 해서 끝까지 본다."""
    out: list[str] = []
    variant = None
    rest = iter(args)
    for word in rest:
        if word == "--variant":
            variant = next(rest, None)
        elif word.startswith("--variant="):
            variant = word.partition("=")[2]
        elif word != "--pure":
            out.append(word)
    if not variant:
        return out
    for at, word in enumerate(out):
        if word in ("--model", "-m") and at + 1 < len(out):
            out[at + 1] = f"{out[at + 1].partition('#')[0]}#{variant}"
            return out
        if word.startswith("--model="):
            out[at] = f"{word.partition('#')[0]}#{variant}"
            return out
    raise NeedsModel(NEEDS_MODEL)


def _own_server_at(args: list[str]) -> Optional[int]:
    """`--standalone` 이 들어갈 자리 - 명령 이름 바로 뒤이고, 이름이 없는 대화 화면이면 맨 앞이다. 받지 않는 명령이면 None."""
    if "--standalone" in args or "--server" in args:
        return None
    if not args or args[0].startswith("-"):
        return None if args and args[0] in ("--version", "-v", "--help", "-h") else 0
    words = _COMMANDS.get(args[0], 0)
    return words if words and len(args) >= words and not any(word.startswith("-") for word in args[1:words]) else None


def _refused(rule: Any) -> Any:
    """물어야 하는 도구(`ask`)를 막은 도구로 적는다."""
    if isinstance(rule, dict):
        return {key: _refused(value) for key, value in rule.items()}
    return "deny" if rule == "ask" else rule


def _told(env: Mapping[str, str], rules: Sequence[dict[str, str]] = (), *, own: bool = True, unasked: bool = False) -> Optional[dict[str, str]]:
    """`OPENCODE_CONFIG_CONTENT` 에 정책(`rules`)과, 그 명령만의 서버(`own`)면 예약 기능을 끄는 말을 더한 환경. 사람이 넣어 둔 글을 읽지 못하면 None 이다.

    `unasked` 는 물을 사람이 없는 격리 실행이다. 물어야 하는 도구는 어차피 거절인데, 함께 쓰는 데이터베이스에 사람이 그 프로젝트에서 남긴 "늘 허용" 이 대신 답한다(2.6.7 실측)."""
    held = env.get(_CONTENT) or ""
    try:
        doc = json.loads(held) if held.strip() else {}
    except ValueError:
        return None
    if not isinstance(doc, dict):
        return None
    if rules:
        policies = doc.get("policies")
        doc["policies"] = [*(policies if isinstance(policies, list) else []), *rules]
    if own:
        doc["automations"] = False
    agents = doc.get("agent")
    for holder in (doc, *(agents.values() if isinstance(agents, dict) else ())) if unasked else ():
        if isinstance(holder, dict) and "permission" in holder:
            holder["permission"] = _refused(holder["permission"])
    return {**env, _CONTENT: json.dumps(doc, ensure_ascii=False)}


def launch(argv: Sequence[str], env: Optional[Mapping[str, str]] = None) -> tuple[list[str], dict[str, str]]:
    """띄우기 직전의 (인자, 환경). OpenCode 가 아니거나 1.x 이면 받은 그대로다(격리 실행에서 2.x 의 로그인 자리만 뺀다). 옮길 수 없으면 화면에 그대로 갈 글을 든 `ValueError` 다."""
    argv, env = list(argv), dict(env or {})
    if not argv or not is_opencode(argv[0]):
        return argv, env
    from backend.executor.adapters.isolation import OPENCODE_DB, OPENCODE_ISOLATION_ENV

    release, sealed = version(argv[0]) or (0,), OPENCODE_ISOLATION_ENV.items() <= env.items()
    if release < (2,):
        if sealed:
            env.pop(OPENCODE_DB, None)
        return argv, env
    command, args, rules = argv[0], argv[1:], [_NO_PLUGINS, _NO_SKILLS] if sealed else []
    if args[:1] == ["export"]:
        args = ["session", *args]
    elif args[:1] == ["run"]:
        rules = rules or ([_NO_PLUGINS] if "--pure" in args else [])
        args = _run_words(args)
        if sealed and release >= _ARCHIVED:
            args.insert(1, "--archived")
    elif args[:1] == ["models"]:
        rules = [*rules, _NO_SERVERS]
    at = _own_server_at(args) if release >= _STANDALONE else None
    if at is not None:
        args = [*args[:at], "--standalone", *args[at:]]
    elif sealed:
        env.pop(OPENCODE_DB, None)
    if rules or at is not None:
        told = _told(env, rules, own=at is not None, unasked=sealed and at is not None and "--auto" not in args)
        if told is None and _NO_PLUGINS in rules:
            raise ValueError(UNREADABLE)
        env = told or env
    return [command, *args], env


async def launch_async(argv: Sequence[str], env: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    """이벤트 루프 위의 `launch` - 판을 읽는 프로그램을 루프 밖에서 기다린다. OpenCode 가 아니면 스레드도 쓰지 않는다."""
    if not argv or not is_opencode(argv[0]):
        return list(argv), env
    return await asyncio.to_thread(launch, argv, env)


#: 서버가 주소를 말하기까지 기다리는 시간(2.6.7 은 0.2초). 바쁜 PC 와 첫 실행의 데이터베이스 옮기기를 셈한다
_UP_SECONDS = 30.0


@contextmanager
def own_server(command: Sequence[str], *, env: Mapping[str, str], cwd: Path, source: str) -> Iterator[Callable[[str], Any]]:
    """이 블록만의 2.x 서버. 받은 함수에 경로(`/api/mcp`)를 주면 그 답의 JSON 을 낸다. 나갈 때 서버와 그것이 띄운 것까지 트리째 끝낸다.

    이 컴퓨터에서만 들리는 빈 포트를 쓰고 비밀번호는 이번 것이라, 사람의 배경 서버와 섞이지 않는다. 뜨지 못하면 `RuntimeError` 다."""
    import httpx

    from backend import _winexec, command_admission, hostpath
    from backend.executor.adapters import cli_common

    argv = [*command, "serve", "--hostname", "127.0.0.1", "--port", "0"]
    command_admission.admit(argv, source)
    word = secrets.token_urlsafe(24)
    apart: dict[str, Any] = {"creationflags": _winexec.NO_WINDOW} if _winexec.WINDOWS else {"start_new_session": True}
    proc = subprocess.Popen(_winexec.resolve([hostpath.resolve_exe(argv[0]), *argv[1:]]), cwd=str(cwd), stdin=subprocess.DEVNULL,
                            env={**(_told(env) or env), "OPENCODE_PASSWORD": word, "OPENCODE_SERVER_PASSWORD": word}, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, **apart)
    tree = _winexec.ProcessTree.attach(proc.pid, kill_on_close=True)
    said: queue.Queue[Optional[str]] = queue.Queue()

    def listen() -> None:
        with proc.stdout as lines:
            for line in lines:
                said.put(line.decode("utf-8", "replace"))
        said.put(None)

    threading.Thread(target=listen, daemon=True, name="nabla-opencode-server").start()
    try:
        until, address = time.monotonic() + _UP_SECONDS, None
        while address is None:
            try:
                line = said.get(timeout=max(0.0, until - time.monotonic()))
            except queue.Empty:
                line = None
            if line is None:
                raise RuntimeError("OpenCode's server did not start")
            address = re.search(r"https?://127\.0\.0\.1:\d+", line)
        with httpx.Client(base_url=address[0], auth=("opencode", word), timeout=20.0, trust_env=False) as client:
            def ask(path: str) -> Any:
                answer = client.get(path)
                answer.raise_for_status()
                return answer.json()

            yield ask
    finally:
        cli_common._kill_sync_tree(proc, tree)
        if tree is not None:
            tree.close()
