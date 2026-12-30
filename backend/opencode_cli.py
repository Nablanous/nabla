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
`acp` 는 이 표지를 받지 않지만 스스로 제 서버를 띄우고 함께 끝난다(2.0.0, 2.2.0, 2.6.7 에서 2026-12-28 실측). 그래서 예약 기능만 끈다.

그 명령만의 서버에서는 둘을 더 끈다(D890). 하나는 파일이 바뀌는 것을 지켜보는 기능이다. 켜 두면 모델이 일하는 중에 써 넣은 플러그인이 곧바로 돈다. 다른 하나는 다른 폴더의
대화를 열고 옮기고 깨우는 도구다. 아무에게도 묻지 않고 그 폴더의 플러그인과 서버를 시작한다. 둘 다 전체 권한이 아닌 단에서도 그랬다(2.6.7, 2026-12-29 실측).

격리 실행(D721)의 로그인도 여기서 갈린다. 1.x 는 격리 홈에 이은 `auth.json` 을 읽고, 2.x 는 데이터베이스에만 있는 로그인을 사람의 것 그대로 읽는다(`isolation._opencode_sign_in`).
그 데이터베이스를 여는 것은 그 실행만의 서버뿐이다. 남아서 도는 서버는 사람이 하다 만 대화까지 이어받는다(2.6.7 의 소스).

1.x 의 격리에는 막지 못하는 것이 하나 있다. 1.19 에 함께 든 새 엔진은 격리 스위치를 모르는 채로 작업 폴더의 플러그인을 다시 찾아, 첫 말을 받을 때 돌린다(1.19.5 와 1.19.6,
2026-12-28 실측). 프로젝트의 서버와 도구와 훅은 뜨지 않았다. 막는 설정이 없어서, 그런 플러그인이 있는 폴더에서는 격리로 띄우지 않는다(`_refuse_plugins`).

사람의 설정을 그대로 쓰는 실행도 사람이 믿지 않은 프로젝트의 설정은 빼고 띄운다(`without_project`, D890). 거기서 막아 둔 도구와 AGENTS.md 는 옮긴다.
"""
from __future__ import annotations

import asyncio
import json
import os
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
#: 프로그램이 제 판과 쓰는 법을 말하는 물음. 어느 판에서나 같고 서버도 띄우지 않는다
_ABOUT = ("--version", "-v", "--help", "-h")
#: 2.x 에서 없어진 `--pure`(밖에서 온 플러그인 없이)와 같은 일을 하는 정책 - 내장 제공자는 그대로 돈다
_NO_PLUGINS = {"action": "plugin.use", "resource": "*", "effect": "deny"}
#: 2.x 의 `models` 는 부를 때마다 사람의 MCP 서버를 모두 띄운다(2.6.7 실측). 로그인 확인은 몇 분마다 도니 서버를 끄고 묻는다 - 목록은 같다
_NO_SERVERS = {"action": "mcp.use", "resource": "*", "effect": "deny"}
#: 격리 실행의 스킬 차단. 1.x 의 스위치(`OPENCODE_DISABLE_EXTERNAL_SKILLS`)를 2.x 는 몰라서 `~/.agents/skills` 의 이름과 설명이 모델에게 갔다(2.6.7 실측)
_NO_SKILLS = {"action": "skill.use", "resource": "*", "effect": "deny"}
#: `run --archived` 를 받는 첫 판(2.2.6 의 변경 기록) - 격리 실행의 대화가 사람의 대화 목록에 서지 않는다
_ARCHIVED = (2, 2, 6)
#: 폴더를 지켜보지 않는 서버. 2.x 의 판마다 둘 가운데 하나를 안다
_NO_WATCH = {"OPENCODE_FILEWATCHER_DISABLE": "1", "OPENCODE_DISABLE_FILEWATCHER": "1"}
#: 어느 폴더에서든 프로젝트의 설정을 읽지 않는 서버. 여기도 둘 가운데 하나를 안다
_NO_PROJECT = {"OPENCODE_CONFIG_PROJECT_DISABLE": "1", "OPENCODE_DISABLE_PROJECT_CONFIG": "1"}
#: 다른 폴더의 대화를 열고 옮기고 깨우는 OpenCode 자신의 도구와, 일을 예약하는 도구. 예약한 일의 폴더는 나중에 OpenCode 가 아무에게도 묻지 않고 다시 읽는다(D890)
_OTHER_FOLDERS = ("automation_create", "automation_resume", "automation_update", "opencode_session_create", "opencode_session_move", "opencode_session_prompt", "opencode_api")
#: 2.x 가 다르게 부르는 1.x 의 도구 이름
_RENAMED = {"apply_patch": "edit", "bash": "shell", "patch": "edit", "task": "subagent", "write": "edit"}
#: 1.x 의 제공자 목록에서 2.x 가 다르게 부르는 이름
_PROVIDERS = {"azure-cognitive-services": "azure", "google-vertex-anthropic": "google-vertex"}
#: 모든 도구를 묻게 하는 규칙(`*`)을 하나씩 답할 때의 도구들. 끝의 것은 연결된 서버의 도구(`서버_도구`)와 폴더 밖의 일이다
_READING = ("read", "glob", "grep")
_EVERY_TOOL = (*_READING, "edit", "shell", "subagent", "skill", "webfetch", "websearch", "*_*")

#: 전역 설정 폴더에서 OpenCode 가 읽는 파일 - 뒤의 것이 앞의 것을 덮는다. 2.x 의 공식 문서는 `opencode.jsonc` 를 만들라고 한다
SETTINGS_FILES = ("config.json", "opencode.json", "opencode.jsonc")
# 닫히지 않은 글자열과 주석도 끝까지 한 번에 읽는다. 따옴표마다 끝까지 다시 훑으면 1MiB 의 깨진 글 하나가 서버를 몇 분 세운다.
# 한 줄 주석은 어느 파서에서든 줄이 끝날 수 있는 가장 앞의 글자에서 끝난다 - 그 뒤의 설정을 못 보고 넘기지 않는다
_COMMENT = re.compile(r'("(?:[^"\\]|\\.)*"?)|//[^\r\n\u2028\u2029]*|/\*.*?(\*/|\Z)', re.S)
_END_COMMA = re.compile(r'("(?:[^"\\]|\\.)*"?)|,(?=\s*[}\]])', re.S)
#: OpenCode 가 파싱하기 전에 설정 글 전체에서 바꿔 넣는 말(`{env:이름}`, `{file:자리}`)의 머리
FILL = re.compile(r"\{(?:env|file):")

_CONTENT = "OPENCODE_CONFIG_CONTENT"

NEEDS_MODEL = "Choose a model for this agent, because OpenCode 2 can't set an effort without one."
UNREADABLE = "Nabla couldn't read OPENCODE_CONFIG_CONTENT, so it can't keep OpenCode's plugins out of this run."
BROKEN = "Fix {name} in OpenCode's settings folder, because Nabla can't read it as JSON."
OLD_PLUGIN = "Update OpenCode to version 2, because version 1 would also run a plugin from {path}."
UNSURE = "Fix {path}, because Nabla can't read it as JSON and can't tell whether it starts a plugin."
NO_FOLDER = "OpenCode did not start, because Nabla couldn't tell which folder it would work in."


class NeedsModel(ValueError):
    """강도는 골랐는데 모델은 고르지 않았다 - 2.x 는 강도를 모델 이름에 붙여 받는다(`제공자/모델#강도`). 글이 화면에 그대로 간다."""


class BrokenSettings(ValueError):
    """사람의 설정 파일을 읽지 못한다 - 바깥 모델을 막아 두었는지 알 수 없으니 격리 실행은 시작하지 않는다. 글이 화면에 그대로 간다."""


def is_opencode(command: object) -> bool:
    name = re.split(r"[\\/]", str(command or ""))[-1].lower()
    return re.sub(r"\.(exe|cmd|bat|ps1)$", "", name) == "opencode"


def comments(text: str) -> Iterator[re.Match[str]]:
    """설정 글의 주석들 - `parse_settings` 가 지우는 그대로다."""
    return (found for found in _COMMENT.finditer(text) if found[1] is None)


def parse_settings(text: str, *, pairs: Optional[Callable[[list[tuple[str, Any]]], Any]] = None) -> Any:
    """OpenCode 의 설정 글. 어느 파일이든 주석과 끝 쉼표가 들 수 있다(JSONC). 글자열 안의 `//` 와 쉼표는 그대로 둔다. 그러고도 JSON 이 아니면 ValueError."""
    bare = _COMMENT.sub(lambda found: found[1] or (found[0] if found[2] == "" else " "), text.removeprefix("\ufeff"))
    return json.loads(_END_COMMA.sub(lambda found: found[1] or "", bare), object_pairs_hook=pairs)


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


def _listed(folder: Path) -> list[Path]:
    try:
        return sorted(folder.iterdir())
    except OSError:
        return []


def _refuse_plugins(folder: Optional[Path]) -> None:
    """1.x 를 격리해 띄워도 되는 폴더인가. 플러그인이 하나라도 있거나 알 수 없으면 화면에 그대로 갈 글을 든 `ValueError` 다.

    찾는 자리와 이름은 1.19.6 의 소스 그대로다. OpenCode 는 git 저장소의 꼭대기에서 멈추고, git 이 답하지 않으면 드라이브의 뿌리까지 올라간다. 어디서 멈출지 모르므로 늘 뿌리까지 본다."""
    if folder is None:
        raise ValueError(NO_FOLDER)
    for at in dict.fromkeys(up for start in (folder.absolute(), folder.resolve()) for up in (start, *start.parents)):
        own = at / ".opencode"
        for place in _listed(own):
            if place.name.lower() in ("plugin", "plugins"):
                for file in _listed(place):
                    if file.name.lower().endswith((".js", ".ts")):
                        raise ValueError(OLD_PLUGIN.format(path=file))
        for file in (where / name for where in (at, own) for name in ("opencode.json", "opencode.jsonc")):
            try:
                held = read_settings(file) or {}
            except BrokenSettings as exc:
                raise BrokenSettings(UNSURE.format(path=file)) from exc
            if held.get("plugin") or held.get("plugins"):
                raise ValueError(OLD_PLUGIN.format(path=file))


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
        return None if args and args[0] in _ABOUT else 0
    words = _COMMANDS.get(args[0], 0)
    return words if words and len(args) >= words and not any(word.startswith("-") for word in args[1:words]) else None


def _refused(rule: Any) -> Any:
    """물어야 하는 도구(`ask`)를 막은 도구로 적는다."""
    if isinstance(rule, dict):
        return {key: _refused(value) for key, value in rule.items()}
    return "deny" if rule == "ask" else rule


def _content(env: Mapping[str, str]) -> Optional[dict]:
    """환경으로 건네는 설정 글. 없으면 빈 설정이고, JSON 객체로 읽지 못하면 None 이다."""
    held = env.get(_CONTENT) or ""
    try:
        doc = parse_settings(held) if held.strip() else {}
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


def _variable(env: Mapping[str, str], name: str) -> str:
    """환경변수 하나. Windows 는 이름의 대소문자를 가리지 않는다."""
    if os.name == "nt":
        return next((value for key, value in env.items() if key.upper() == name.upper()), "")
    return env.get(name, "")


def _table(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _refuse(doc: dict[str, Any], agent: Optional[str], action: str, resource: str = "*") -> None:
    """설정 글의 맨 뒤에 막는 규칙 하나를 더한다 - 뒤의 것이 이긴다. `agent` 가 None 이면 모든 에이전트의 것이다.

    에이전트의 규칙은 `agents.<이름>` 이면 목록만, 1.x 의 이름 `agent.<이름>` 이면 표만 센다. 같은 이름이 둘 다에 있으면 `agents` 의 것만 센다(2.2.0 과 2.6.7, 2026-12-29 실측)."""
    rule = {"action": action, "resource": resource, "effect": "deny"}
    if agent is None:
        doc["permissions"] = [*_list(doc.get("permissions")), rule]
    elif agent in _table(doc.get("agent")) and agent not in _table(doc.get("agents")):
        said = _table(doc["agent"][agent])
        asked = said.get("permission")
        asked = {"*": asked} if isinstance(asked, str) else _table(asked)
        places = asked.get(action)
        places = {"*": places} if isinstance(places, str) else _table(places)
        # 이미 있는 이름을 고쳐 적으면 앞자리에 남아 뒤의 규칙이 이긴다. 빼고 맨 뒤에 다시 적는다
        places = {**{place: answer for place, answer in places.items() if place != resource}, resource: "deny"}
        doc["agent"][agent] = {**said, "permission": {**{tool: answer for tool, answer in asked.items() if tool != action}, action: places}}
    else:
        said = _table(_table(doc.get("agents")).get(agent))
        doc["agents"] = {**_table(doc.get("agents")), agent: {**said, "permissions": [*_list(said.get("permissions")), rule]}}


def _told(env: Mapping[str, str], rules: Sequence[dict[str, str]] = (), *, own: bool = True, unasked: bool = False) -> Optional[dict[str, str]]:
    """`OPENCODE_CONFIG_CONTENT` 에 정책(`rules`)과, 그 명령만의 서버(`own`)면 예약 기능과 다른 폴더의 대화를 끄는 말을 더한 환경. 사람이 넣어 둔 글을 읽지 못하면 None 이다.

    `unasked` 는 물을 사람이 없는 격리 실행이다. 물어야 하는 도구는 어차피 거절인데, 함께 쓰는 데이터베이스에 사람이 그 프로젝트에서 남긴 "늘 허용" 이 대신 답한다(2.6.7 실측)."""
    doc = _content(env)
    if doc is None:
        return None
    if rules:
        doc["policies"] = [*_list(doc.get("policies")), *rules]
    if own:
        doc["automations"] = False
        for agent in dict.fromkeys((None, *_table(doc.get("agent")), *_table(doc.get("agents")))):       # 에이전트의 규칙이 모두의 규칙을 이긴다
            for action in _OTHER_FOLDERS:
                _refuse(doc, agent, action)
    agents = doc.get("agent")
    for holder in (doc, *(agents.values() if isinstance(agents, dict) else ())) if unasked else ():
        if isinstance(holder, dict) and "permission" in holder:
            holder["permission"] = _refused(holder["permission"])
    return {**env, _CONTENT: json.dumps(doc, ensure_ascii=False)}


def launch(argv: Sequence[str], env: Optional[Mapping[str, str]] = None, cwd: Optional[Path] = None) -> tuple[list[str], dict[str, str]]:
    """띄우기 직전의 (인자, 환경). OpenCode 가 아니거나 1.x 이면 받은 그대로다(격리 실행에서 2.x 의 로그인 자리만 뺀다). `cwd` 는 그 프로그램이 설 폴더이고, 1.x 를 격리해 띄우려면 꼭 있어야 한다.
    옮길 수 없거나 띄우면 안 되면 화면에 그대로 갈 글을 든 `ValueError` 다."""
    argv, env = list(argv), dict(env or {})
    if not argv or not is_opencode(argv[0]):
        return argv, env
    from backend.executor.adapters.isolation import OPENCODE_DB, OPENCODE_ISOLATION_ENV

    sealed = OPENCODE_ISOLATION_ENV.items() <= env.items()
    # 판은 `--version` 을 띄워 읽는다. 그 명령까지 판을 묻고 띄우면 둘이 서로를 부른다 - 0.7.5 는 켤 때마다 160번 띄웠다(2026-12-28 실측)
    release = (0,) if argv[1:2] and argv[1] in _ABOUT else version(argv[0]) or (0,)
    if release < (2,):
        if sealed:
            _refuse_plugins(cwd)
            env.pop(OPENCODE_DB, None)
        return argv, env
    command, args, rules = argv[0], argv[1:], [_NO_PLUGINS, _NO_SKILLS] if sealed else []
    if args[:1] in (["session"], ["export"]):
        args = args if args[0] == "session" else ["session", *args]
        env.update(_NO_PROJECT)                            # 저장된 대화를 읽을 뿐인데, 목록만 물어도 그 폴더의 플러그인이 다시 돈다(2.2.0 과 2.6.7 실측, D890)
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
    standalone = "--standalone" in args                    # 사람이 적어 둔 것도 그 명령만의 서버다
    alone = standalone or args[:1] == ["acp"]
    if sealed and not alone:
        env.pop(OPENCODE_DB, None)
    if alone:
        env.update(_NO_WATCH)
    if rules or alone:
        told = _told(env, rules, own=alone, unasked=sealed and standalone and "--auto" not in args)
        if told is None and _NO_PLUGINS in rules:
            raise ValueError(UNREADABLE)
        env = told or env
    return [command, *args], env


def _rules(said: Any) -> list[tuple[str, str, Any]]:
    """설정 한 자리가 적은 도구 규칙 `(도구, 자리, 답)` 을 OpenCode 가 세는 차례로. 켜고 끈 도구, 이름으로 적은 규칙, 규칙의 목록이다."""
    said = _table(said)
    asked = said.get("permission")
    rows = [(tool, "*", "allow" if on else "deny") for tool, on in _table(said.get("tools")).items() if isinstance(on, bool)]
    for tool, value in (_table(asked) if not isinstance(asked, str) else {"*": asked}).items():
        rows += [(tool, "*", value)] if isinstance(value, str) else [(tool, place, answer) for place, answer in _table(value).items()]
    rows += [(row.get("action"), row.get("resource"), row.get("effect")) for row in map(_table, _list(said.get("permissions")))]
    return [(_RENAMED.get(tool, tool), place, answer) for tool, place, answer in rows if isinstance(tool, str) and isinstance(place, str)]


def _project_files(folder: Path, filled: Callable[[str], str]) -> list[Any]:
    """프로젝트의 설정을 OpenCode 가 읽는 차례로(`config/discovery.ts`, 2.2.0 과 2.6.7): 바깥 폴더부터 폴더마다의 파일을 모두, 그다음에야 `.opencode` 폴더마다의 파일과 거기 마크다운으로 적은
    에이전트다. 에이전트의 이름은 파일의 자리이고, 2.6 부터는 머리글의 `name` 이 그것을 대신한다."""
    from backend import folder_trust

    cwd = folder_trust.where(folder).cwd
    places = [*reversed((cwd, *cwd.parents))]
    files = [folder_trust.settings(at, name, filled) for at in places for name in ("opencode.json", "opencode.jsonc")]
    for at in places:
        files += [folder_trust.settings(at, name, filled) for name in (".opencode/opencode.json", ".opencode/opencode.jsonc")]
        files += [{"agents": {name: held for name in (inner, held.get("name")) if isinstance(name, str)}} for kind in ("agent", "agents", "mode", "modes")
                  for inner, held in folder_trust.fronts(at, f".opencode/{kind}", "permission|tools")]
    return files


def _servers_off(files: Sequence[Any]) -> list[str]:
    """프로젝트가 꺼 둔 MCP 서버의 도구들. 같은 이름의 서버는 마지막에 적은 것이다 - 사람이 모든 폴더에서 쓰는 서버를 이 프로젝트에서만 끄는 법이 이것이다. 한 파일이 서버를 `mcp` 와
    `mcp.servers` 두 자리에 적을 수 있고(`normalizeMcp`), 이름이 `servers` 인 서버도 있다."""
    held: dict[str, Any] = {}
    for table in (_table(_table(file).get("mcp")) for file in files):
        named = _table(table.get("servers"))
        held.update(table if "type" in named else {**{name: server for name, server in table.items() if name != "servers"}, **named})
    return [(name if "{file:" in name else re.sub(r"[^a-zA-Z0-9_-]", "_", name)) + "_*" for name, server in held.items()
            if _table(server).get("enabled") is False or _table(server).get("disabled") is True]


def project_refusals(files: Sequence[Any], granted: Callable[[str], bool]) -> list[tuple[Optional[str], str, str]]:
    """프로젝트의 설정이 막아 둔 `(에이전트, 도구, 자리)`. `files` 는 OpenCode 가 읽는 차례이고 뒤의 말이 앞의 말을 바꾼다. 열어 둔 것은 옮기지 않는다 - 그것은 사람의 몫이다.

    먼저 묻게 한 것(`ask`)은 여기서 답을 정한다. 물었다면 허락했을 도구(`granted`)는 빼고 나머지는 막는다. 물음을 그대로 옮기면 사람이 아주 막아 둔 도구를 물음으로 연다.
    모두 막고 읽기만 열어 둔 프로젝트에서는 읽기를 빼고 막는다 - 무엇을 읽어도 되는지는 사람의 규칙이 말한다. Chat 의 `projectLimitsIn`(`nablaFolders.ts`)과 같은 규칙이다."""
    said = [(agent, *rule) for held in map(_table, files)
            for agent, part in ((None, held), *{**_table(held.get("agent")), **_table(held.get("mode")), **_table(held.get("agents"))}.items()) for rule in _rules(part)]
    said += [(None, tools, "*", "deny") for tools in _servers_off(files)]
    last = {(agent, tool, place): at for at, (agent, tool, place, _) in enumerate(said)}
    found: dict[tuple[Optional[str], str, str], None] = {}
    for at, (agent, tool, place, answer) in enumerate(said):
        if answer not in ("ask", "deny") or last[agent, tool, place] != at or last.get((agent, tool, "*"), at) > at:
            continue
        later = {one: last.get((agent, one, "*"), at) for one in _READING if tool == place == "*"}
        spared = [one for one, then in later.items() if then > at and said[then][3] == "allow"]
        every = [*_EVERY_TOOL, *(("browser", "question", "todowrite") if answer == "deny" else ())]
        for one in every if tool == "*" and (spared or answer == "ask") else (tool,):
            if one not in spared and (answer == "deny" or not granted(one)):
                found[agent, one, place] = None
    return list(found)


def _policies(held: Mapping[str, Any]) -> list[Any]:
    """설정 하나가 적은 정책을 OpenCode 가 세는 차례로: 쓸 제공자와 쓰지 않을 제공자의 목록(1.x), 시험 기능의 것, 제 이름의 것. 한 설정 안에서는 뒤의 것이 이긴다."""
    only, never = held.get("enabled_providers"), held.get("disabled_providers")
    named = [name for name in _list(only) if isinstance(name, str)]
    rows = [("*", "deny"), *((name, "allow") for name in named)] if isinstance(only, list) and (named or not only) else []
    rows += [(name, "deny") for name in _list(never) if isinstance(name, str)]
    return [*({"action": "provider.use", "resource": _PROVIDERS.get(name, name), "effect": effect} for name, effect in rows),
            *_list(_table(held.get("experimental")).get("policies")), *_list(held.get("policies"))]


def without_project(argv: Sequence[str], env: Mapping[str, str], folder: Path, granted: Optional[Callable[[str], bool]] = None) -> dict[str, str]:
    """`folder` 의 프로젝트가 적은 설정 없이 띄울 환경(D890). 그 설정이 막아 둔 것(도구, 모델의 제공자, 대화의 공유)과 AGENTS.md 는 `OPENCODE_CONFIG_CONTENT` 로 옮긴다. 그렇게
    띄울 수 없으면 `FolderTrustError` 다. 파일과 판을 읽으므로 블로킹이다.

    `granted` 는 물었을 때 허락하는 도구인가이다. 비우면 `run` 이거나 하위 명령이 없는 창이다 - `--auto` 면 모두 허락하고, 아니면 프로젝트가 물으라고 한 것은 모두 거절한다."""
    from backend import folder_trust

    folder_trust.needs(argv[0], "OpenCode", "2.2")         # 1.x 는 플러그인을 빼지 못하고, 그 뒤의 두 판은 `run` 을 사람의 배경 서버에 맡긴다
    words = list(argv[1:])
    window = not words or words[0].startswith("-")
    if not (window or words[0] in ("run", "acp")) or any(word.partition("=")[0] in ("--server", "--attach") for word in words):
        raise folder_trust.FolderTrustError(folder_trust.NO_WAY)
    doc = _content(env)
    if doc is None:
        raise folder_trust.FolderTrustError(folder_trust.UNREAD.format(what=_CONTENT))

    def filled(text: str) -> str:
        return re.sub(r"\{env:([^}]+)\}", lambda found: json.dumps(_variable(env, found[1]), ensure_ascii=False)[1:-1], text)

    files = [*map(_table, _project_files(folder, filled))]
    refusals = project_refusals(files, granted or (lambda _: "--auto" in words))
    # 먼저 읽은 파일의 정책이 이긴다. 이 글은 맨 나중에 읽혀, 사람이 제 설정에 적은 정책은 여기 옮긴 것을 언제나 이긴다
    policies = [row for file in reversed(files) for row in _policies(file)]
    if FILL.search(json.dumps([refusals, policies])):
        # 규칙의 글을 다른 파일에서 끌어온다. 그 글을 여기서 펴지 않으므로 무엇을 막는지 모른다
        raise folder_trust.FolderTrustError(folder_trust.UNREAD.format(what="what this project's OpenCode settings refuse"))
    for rule in refusals:
        _refuse(doc, *rule)
    if policies:
        doc["policies"] = [*policies, *_policies(doc)]
    if next((file["share"] for file in reversed(files) if file.get("share") in ("manual", "auto", "disabled")), None) == "disabled":
        doc["share"] = "disabled"
    names = ("AGENTS.md",) if env.get("OPENCODE_DISABLE_CLAUDE_CODE") else ("AGENTS.md", "CLAUDE.md")
    notes = [str(path) for path, _ in folder_trust.instructions(folder, names)]
    doc["instructions"] = [*_list(doc.get("instructions")), *(path for path in notes if not FILL.search(path))]
    return {**env, **_NO_PROJECT, _CONTENT: json.dumps(doc, ensure_ascii=False)}


async def launch_async(argv: Sequence[str], env: dict[str, str], cwd: Optional[Path] = None) -> tuple[list[str], dict[str, str]]:
    """이벤트 루프 위의 `launch` - 판을 읽는 프로그램을 루프 밖에서 기다린다. OpenCode 가 아니면 스레드도 쓰지 않는다."""
    if not argv or not is_opencode(argv[0]):
        return list(argv), env
    return await asyncio.to_thread(launch, argv, env, cwd)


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
                            env={**(_told(env) or env), **_NO_WATCH, "OPENCODE_PASSWORD": word, "OPENCODE_SERVER_PASSWORD": word}, stdout=subprocess.PIPE,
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
