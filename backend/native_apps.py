"""에이전트 자기 설정에 카탈로그 앱과 공식 앱(`app_directory`)을 넣고 빼는 공식 경로 — Agent Hub › 에이전트 › Apps 의 Add · Remove · Sign in.

D500 의 다리(`app_connections` · `app_delivery`)는 Nabla 가 쥔 비밀로 호출마다 앱을 넘긴다. 이 모듈은 반대쪽이다. 사람이 누른 Add 한 번에
그 에이전트의 **자기** 설정에 앱을 적어서, 그 에이전트의 모든 세션(자기 TUI 포함)이 앱을 본다. D500 의 "Nabla 는 에이전트의 MCP 설정을
쓰지 않는다" 를 이 명시적 동작에 한해 바꾼다. Nabla 는 이 경로의 비밀을 하나도 갖지 않는다 — 로그인은 에이전트 자기 경로가 한다.

## 경로 표(`ROUTES`)

하네스마다 공식 경로가 다르다. 비대화형 CLI 명령이 있으면 백엔드가 돌린다(`Run`). 명령이 대화형뿐이면 앱 안 터미널에서 사람이 마친다
(`Terminal` — 로그인 세션 D474 와 같은 문 · 같은 `agent_login.start`). CLI 에 명령이 없으면 문서화된 JSON 설정 파일을 고친다(`Edit`).
그 에이전트 자기 앱에서만 되는 일은 안내 한 줄이다(`Note`). argv 는 이 표의 상수 · 카탈로그 값 · 검증한 선택값으로만 짓고, 실행 파일은
argv 첫 낱말을 PATH 에서 찾은 공식 CLI 다(로스터의 command 는 띄우지 않는다 — `agent_login.plan` 과 같은 규칙).

## 상태(`classify`)

카탈로그 앱 하나가 그 에이전트 설정의 어디 있는지는 닫힌 집합(`STATES`)이다. 맞대기는 인벤토리의 표시용 대상만 쓴다(URL 은 scheme://host,
stdio 는 실행기가 받는 패키지) — 설정의 인자 · 헤더 · 쿼리는 비밀을 싣기 쉬워 인벤토리가 이미 버렸다.

## 쓰기 규칙

에이전트당 쓰기는 하나씩이다(두 번째는 409). 쓰기 전에 설정을 새로 읽어 상태를 다시 정하고, 쓴 뒤에는 인벤토리 캐시를 버린다.
로그에는 하네스 · 앱 · 단계 종류 · 종료 코드만 남기고 argv 값 · 파일 내용 · CLI 출력은 남기지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import stat
import subprocess
import threading
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, ClassVar, Iterable, Iterator, Mapping, Optional

from backend import _winexec, agent_login, app_catalog, app_directory, atomic_io, audit, harness_catalog, harness_inventory, opencode_cli, repository_edit, roster
from backend.harness_inventory import agy, claude, context, gemini, hermes, kimi, opencode, safe, write
from backend.harness_inventory.context import Ctx, InventoryError
from backend.harness_inventory.model import Server

log = logging.getLogger(__name__)

STATES = ("available", "added", "plugin", "elsewhere", "conflict", "unavailable")
NAME = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
CHECKED = "2026-11-04"
NO_ROUTE = "Nabla has no official way to add apps to this agent"
NOT_OFFERED = "This app isn't offered for this agent"
BUSY = "Another change to this agent's apps is still running"

_TIMEOUT = 60.0
_MAX_EDIT_BYTES = 1024 * 1024
_EDIT_ATTEMPTS = 3
_OWNER_ONLY = 0o600
#: 터미널 단계를 연 뒤 이만큼은 보기마다 설정을 새로 읽는다 — 끝난 시점을 알 길이 없어 10초 캐시가 끝난 쓰기를 가리지 않게.
_READ_THROUGH = 600.0
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
#: URL 을 인자로 받는 범용 중계 패키지 — 패키지만으로는 어느 앱인지 모른다. 이름이 같을 때만 같은 앱으로 본다.
_PROXY_KEYS = frozenset({"pkg:mcp-remote"})
_FOLDER_FORBIDDEN = frozenset('"%!^&|<>')


class NativeError(Exception):
    """화면에 그대로 나가는 영어 한 줄과 HTTP 상태."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class CommandFailed(NativeError):
    """공식 명령이 실패했다 — 화면에는 짧은 사람 말을 내고 종료 코드 · 가린 진단은 속성에 보존한다."""

    def __init__(self, message: str, code: Optional[int] = None, *, diagnostic: str = ""):
        super().__init__(502, message)
        self.code = code
        self.diagnostic = diagnostic


# ── 서버 · 단계 ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Http:
    url: str
    client_id: Optional[str] = None
    callback_port: Optional[int] = None


@dataclass(frozen=True)
class Stdio:
    command: str
    args: tuple[str, ...] = ()


@dataclass(frozen=True)
class NativeServer:
    """에이전트 설정에 적을 서버 하나. 이름은 카탈로그 앱 id 다."""

    name: str
    endpoint: Http | Stdio
    sign_in: bool

    @property
    def key(self) -> Optional[str]:
        match self.endpoint:
            case Http(url=url):
                return _key(safe.url_target(url))
            case Stdio(command=command, args=args):
                return _key(safe.command_target(command, args))


@dataclass(frozen=True)
class Run:
    """백엔드가 돌리는 공식 비대화형 명령. `args[0]` 은 PATH 에서 찾을 공식 실행 파일 이름이다."""

    args: tuple[str, ...]
    optional: bool = False      # 실패해도 다음 단계로 간다(OAuth 앱을 빼기 전의 로그아웃)
    #: 이 명령이 고치는 설정 파일 — 주면 `add` · `remove` 가 그 파일의 잠금(`_file_lock`, 파일을 고치는 `Edit` 와 같은 잠금)을 판정 전에 잡아
    #: 명령이 끝날 때까지 쥔다(`_config_locks`). 같은 홈을 쓰는 에이전트 둘의 쓰기가 Nabla 안에서 줄을 서서, 한쪽이 다른 쪽을 덮어쓰지 않는다.
    lock: Optional[Path] = None
    kind: ClassVar[str] = "run"


@dataclass(frozen=True)
class Edit:
    """문서화된 JSON 설정 파일의 한 항목. `value` 가 None 이면 지운다 — 그때 항목의 대상이 `expect` 여야 한다."""

    path: Path
    label: str
    container: tuple[str, ...]
    name: str
    value: Optional[dict]
    expect: Optional[str] = None
    kind: ClassVar[str] = "edit"


@dataclass(frozen=True)
class Terminal:
    """앱 안 터미널에서 사람이 마치는 공식 대화형 명령."""

    args: tuple[str, ...]
    kind: ClassVar[str] = "terminal"


@dataclass(frozen=True)
class Note:
    """그 에이전트 자기 앱에서만 되는 일 — 안내 한 줄."""

    text: str
    kind: ClassVar[str] = "note"


Op = Run | Edit | Terminal | Note


@dataclass(frozen=True)
class Route:
    family: str                 # 카탈로그 `native.families` 의 키
    name: str                   # 화면의 하네스 이름(인벤토리 수집기의 NAME 과 같다)
    docs: tuple[str, ...]
    checked: str
    cli: Optional[str]          # 이 경로를 잰 판
    where: Callable[[Ctx], str]
    add: Callable[[Ctx, NativeServer], tuple[Op, ...]]
    remove: Callable[[Ctx, NativeServer], tuple[Op, ...]]
    sign_in: Callable[[Ctx, str, str], Op]      # (맥락, 서버 이름, 앱 표시 이름)
    profile_env: tuple[str, ...] = ()           # 터미널 단계에 넘기는 프로필 폴더 변수(`agent_login` 과 같은 검사)
    add_note: Optional[str] = None              # Add 창에 보이는 알아 둘 것 한 줄(`{app}` 자리에 앱 이름)


# ── 카탈로그 → 제안 ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Choice:
    id: str
    label: str
    value: str


@dataclass(frozen=True)
class Option:
    id: str
    kind: str                   # choice | text | folder
    label: str
    required: bool
    default: Optional[str] = None
    choices: tuple[Choice, ...] = ()
    pattern: Optional[str] = None

    def parse(self, raw: object) -> str:
        """사람이 보낸 값 → 자리표시자에 넣을 값. 틀리면 400."""
        if raw is not None and not isinstance(raw, str):
            raise NativeError(400, f"{self.label} must be text")
        text = (raw or "").strip() or self.default
        if not text:
            if self.required:
                raise NativeError(400, f"{self.label} is required")
            return ""
        if self.kind == "choice":
            choice = next((c for c in self.choices if c.id == text), None)
            if choice is None:
                raise NativeError(400, f"{self.label} must be one of: {', '.join(c.id for c in self.choices)}")
            return choice.value
        if self.kind == "text":
            if not re.fullmatch(self.pattern or "", text):
                raise NativeError(400, f"{self.label} doesn't have the expected format")
            return text
        if not _local_folder(text):
            raise NativeError(400, f"{self.label} must be an existing folder on this computer")
        return text

    def shown(self) -> str:
        """미리보기 값 — 기본 선택이 있으면 그 값, 없으면 `<project ref>` 같은 자리표시."""
        default = next((c.value for c in self.choices if c.id == self.default), None)
        return default or f"<{self.id.replace('_', ' ')}>"

    def to_json(self) -> dict:
        return {"id": self.id, "kind": self.kind, "label": self.label, "required": self.required, "default": self.default,
                "choices": [{"id": c.id, "label": c.label, "value": c.value} for c in self.choices], "pattern": self.pattern}


@dataclass(frozen=True)
class Offer:
    """한 하네스에 내는 카탈로그 앱 하나 — 하네스별 덮어쓰기까지 반영했고 자리표시자는 아직 남아 있다."""

    app: str
    title: str
    docs: tuple[str, ...]
    sign_in: bool
    downloads: Optional[str]
    endpoint: Http | Stdio
    options: tuple[Option, ...]

    def values(self, raw: object) -> dict[str, str]:
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise NativeError(400, "Options must be an object")
        if set(raw) - {o.id for o in self.options}:
            raise NativeError(400, f"{self.title} has no option with that name")
        return {o.id: o.parse(raw.get(o.id)) for o in self.options}

    def preview_values(self) -> dict[str, str]:
        return {o.id: o.shown() for o in self.options}

    def server(self, values: Mapping[str, str]) -> NativeServer:
        def fill(text: str) -> str:
            return _PLACEHOLDER.sub(lambda m: values[m[1]], text)

        match self.endpoint:
            case Http(url=url, client_id=client, callback_port=port):
                endpoint: Http | Stdio = Http(fill(url), client, port)
            case Stdio(command=command, args=args):
                endpoint = Stdio(fill(command), tuple(fill(a) for a in args))
        return NativeServer(self.app, endpoint, self.sign_in)


def _endpoint(server: dict, oauth: Optional[dict]) -> Http | Stdio:
    if server["transport"] == "http":
        return Http(str(server["url"]), (oauth or {}).get("client_id"), (oauth or {}).get("callback_port"))
    return Stdio(str(server["command"]), tuple(str(a) for a in server.get("args") or ()))


def _option(raw: dict) -> Option:
    choices = tuple(Choice(str(c["id"]), str(c["label"]), str(c["value"])) for c in raw.get("choices") or ())
    return Option(id=str(raw["id"]), kind=str(raw["kind"]), label=str(raw["label"]), required=bool(raw["required"]),
                  default=raw.get("default"), choices=choices, pattern=raw.get("pattern"))


def offer_for(app: dict, family: str) -> Optional[Offer]:
    """카탈로그 행 → 그 하네스에 내는 제안. `native` 가 없거나 `families` 가 그 하네스를 빼면 None."""
    native = app.get("native")
    if not native:
        return None
    if not NAME.fullmatch(str(app["id"])):
        raise ValueError(f"catalog app id {app['id']!r} can't be a server name")
    families = native.get("families")
    if families is not None and family not in families:
        return None
    override = (families or {}).get(family) or {}
    return Offer(app=app["id"], title=app["name"], docs=tuple(native["docs"]), sign_in=bool(native["sign_in"]),
                 downloads=override.get("downloads", native.get("downloads")),
                 endpoint=_endpoint(override.get("server") or native["server"], override.get("oauth")),
                 options=tuple(_option(o) for o in native.get("options") or ()))


# ── 상태 ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Placement:
    state: str
    name: str                           # 에이전트 설정 속 이름(available 이면 적을 이름)
    server: Optional[Server] = None     # 맞은 인벤토리 줄


def _key(target: Optional[str]) -> Optional[str]:
    """표시용 대상 → 맞대기 열쇠. URL 은 소문자 scheme://host[:port], stdio 는 실행기가 받는 패키지 이름(판 표시는 뗀다)."""
    if not target:
        return None
    if "://" in target:
        return target.lower()
    _, _, package = target.partition(" ")
    if not package or " " in package:
        return None
    at = package.rfind("@")
    return "pkg:" + (package[:at] if at > 0 else package).lower()


def _origin(server: Server) -> str:
    source = server.source or "user"
    return "user" if source == "user" else "plugin" if source.startswith("plugin") else "other"


def classify(name: str, key: Optional[str], servers: Iterable[Server]) -> Placement:
    """앱(설정 속 이름 `name`, 맞대기 열쇠 `key`)이 이 서버 목록의 어디 있는가. `key` 가 None 이면 이 하네스에 내지 않는 앱이다.

    앞 줄이 이긴다: 사용자 설정의 같은 이름 · 같은 대상 → 플러그인이 낸 같은 대상 → 다른 이름(또는 가져온 설정)의 같은 대상 →
    같은 이름의 다른 대상. 범용 중계(`mcp-remote`)는 대상이 같아도 이름이 같을 때만 같은 앱이다.
    """
    if key is None:
        return Placement("unavailable", name)
    rows = list(servers)
    distinct = key not in _PROXY_KEYS

    def same(s: Server) -> bool:
        return _key(s.target) == key and (distinct or s.name == name)

    rules: tuple[tuple[str, Callable[[Server], bool]], ...] = (
        ("added", lambda s: s.name == name and same(s) and _origin(s) == "user"),
        ("plugin", lambda s: same(s) and _origin(s) == "plugin"),
        ("elsewhere", same),
        ("conflict", lambda s: s.name == name),
    )
    for state, test in rules:
        hit = next((s for s in rows if test(s)), None)
        if hit is not None:
            return Placement(state, hit.name, hit)
    return Placement("available", name)


# ── 경로 표 ──────────────────────────────────────────────────────────────────


def _url(server: NativeServer) -> str:
    """OAuth 클라이언트를 싣지 못하는 경로의 URL — 카탈로그가 그런 하네스에 client id 를 주면 짓지 않는다."""
    assert isinstance(server.endpoint, Http)
    if server.endpoint.client_id:
        raise ValueError(f"{server.name}: this route can't carry an OAuth client")
    return server.endpoint.url


def _logout_first(program: str, server: NativeServer) -> tuple[Op, ...]:
    """OAuth 앱을 빼기 전에 저장된 자격을 지운다 — 실패해도(로그인한 적 없음) 빼기는 이어 간다."""
    return (Run((program, "mcp", "logout", server.name), optional=True),) if server.sign_in else ()


def _edit(ctx: Ctx, path: Path, container: tuple[str, ...], server: NativeServer, value: Optional[dict]) -> Edit:
    return Edit(path=path, label=ctx.label(path), container=container, name=server.name, value=value,
                expect=server.key if value is None else None)


def _json_entry(server: NativeServer, *, url_key: str = "url") -> dict:
    match server.endpoint:
        case Http():
            return {url_key: _url(server)}
        case Stdio(command=command, args=args):
            return {"command": command, "args": list(args)}


def _claude_add(ctx: Ctx, s: NativeServer) -> tuple[Op, ...]:
    match s.endpoint:
        case Http(url=url, client_id=client, callback_port=port):
            extra = (*(("--client-id", client) if client else ()), *(("--callback-port", str(port)) if port else ()))
            return (Run(("claude", "mcp", "add", "-s", "user", "-t", "http", s.name, url, *extra)),)
        case Stdio(command=command, args=args):
            return (Run(("claude", "mcp", "add", "-s", "user", s.name, "--", command, *args)),)


def _codex_add(ctx: Ctx, s: NativeServer) -> tuple[Op, ...]:
    match s.endpoint:
        case Http():
            # URL 서버는 쓰고 나서 서버가 OAuth 를 받으면 그 자리에서 브라우저 로그인을 기다린다 — 터미널에서 돈다
            return (Terminal(("codex", "mcp", "add", s.name, "--url", _url(s))),)
        case Stdio(command=command, args=args):
            return (Run(("codex", "mcp", "add", s.name, "--", command, *args)),)


def _grok_add(ctx: Ctx, s: NativeServer) -> tuple[Op, ...]:
    match s.endpoint:
        case Http():
            return (Run(("grok", "mcp", "add", "-s", "user", "-t", "http", s.name, _url(s))),)
        case Stdio(command=command, args=args):
            return (Run(("grok", "mcp", "add", "-s", "user", s.name, "--", command, *args)),)


def _agy_file(ctx: Ctx) -> Path:
    """Antigravity 의 MCP 설정 — 앱 · IDE · CLI 가 같이 읽는 전역 파일(공식 문서의 "raw config"). 수집기가 읽고 `agy mcp add` 가 쓰는 자리다.

    agy 는 홈을 `USERPROFILE`(없으면 `HOME`)에서 찾는다. 그 에이전트의 환경(`ctx.env`)으로 띄우면 수집기와 같은 이 파일에 쓴다(1.3.4,
    2026-11-04 임시 홈 실측 — 실제 홈의 파일은 바뀌지 않았다).
    """
    return agy._config_dir(ctx) / "mcp_config.json"


def _agy_add(ctx: Ctx, s: NativeServer) -> tuple[Op, ...]:
    """`agy mcp add` — 2026-11-05 owner 결정으로 파일 편집에서 이 명령으로 바꿨다(D583 의 6). 모델 · 계정을 쓰지 않는 설정 명령이다.

    도움말(1.3.4): 플래그는 이름 앞이어야 하고, `-` 로 시작하는 인자는 명령 앞의 `--` 뒤에 둔다. 이 명령은 "Add or update" 라 같은 이름이
    있으면 덮어쓴다 — `add` 는 그 이름이 빈 때(`available`)만 이 단계를 짓고, 그 판정부터 명령 끝까지 그 파일의 잠금 안이다(`Run.lock` ·
    `_config_locks`).
    """
    lock = _agy_file(ctx)
    match s.endpoint:
        case Http():
            return (Run(("agy", "mcp", "add", "--type", "http", s.name, _url(s)), lock=lock),)
        case Stdio(command=command, args=args):
            return (Run(("agy", "mcp", "add", "--type", "stdio", s.name, "--", command, *args), lock=lock),)


def _kimi_file(ctx: Ctx) -> Path:
    return kimi._home(ctx) / "mcp.json"


def _opencode_file(ctx: Ctx) -> Path:
    """전역 설정 — opencode 는 xdg-basedir 를 따른다(Windows 도 `~/.config/opencode`)."""
    return (ctx.env_path("XDG_CONFIG_HOME") or ctx.home / ".config") / "opencode" / "opencode.json"


def _opencode_at(ctx: Ctx, name: str) -> tuple[str, ...]:
    """그 앱이 적힌 자리. 넣을 때는 두 판이 다 읽는 1.x 의 꼴(`mcp` 바로 아래)로 넣지만, 2.x 로 옮긴 설정에는 `mcp.servers` 아래에 있다(2.6.7 은 한 파일에
    섞여 있어도 둘 다 읽는다, 2026-12-27 실측). 파일을 못 읽으면 1.x 의 자리다 - 고치는 쪽이 까닭을 말한다."""
    try:
        return opencode.keys_of(write.read_json(ctx, _opencode_file(ctx)), name) or ("mcp",)
    except write.SwitchError:
        return ("mcp",)


def _opencode_entry(s: NativeServer) -> dict:
    match s.endpoint:
        case Http():
            return {"type": "remote", "url": _url(s), "enabled": True}
        case Stdio(command=command, args=args):
            return {"type": "local", "command": [command, *args], "enabled": True}


def _cursor_file(ctx: Ctx) -> Path:
    """수집기와 같은 규칙 — Cursor 는 `os.homedir()` 기준이라 USERPROFILE 만 따른다."""
    return ctx.home / ".cursor" / "mcp.json"


def _cursor_add(ctx: Ctx, s: NativeServer) -> tuple[Op, ...]:
    match s.endpoint:
        case Http(url=url, client_id=client):
            entry = {"url": url, **({"auth": {"CLIENT_ID": client}} if client else {})}
        case Stdio(command=command, args=args):
            entry = {"command": command, "args": list(args)}
    # `cursor-agent mcp enable` 은 돌리지 않는다. 문서는 "local approved list" 라고만 하고 어느 폴더에 묶이는지 말하지 않는데, 이 명령은
    # 버리는 스크래치 폴더에서 돌아 사람이 쓰는 폴더의 승인이 된다는 보장이 없다. 승인은 Cursor Agent 가 처음 쓸 때 묻는다(Add 창의 한 줄)
    return (_edit(ctx, _cursor_file(ctx), ("mcpServers",), s, entry),)


def _hermes_head(ctx: Ctx) -> tuple[str, ...]:
    """프로필은 `mcp` 앞에 둬야 읽힌다(0.20.2 — `mcp add --args` 뒤는 자식 명령의 인자다)."""
    profile = roster.hermes_profile_of_agent(ctx.doc)
    return ("hermes", "--profile", profile) if profile else ("hermes",)


def _hermes_add(ctx: Ctx, s: NativeServer) -> tuple[Op, ...]:
    # 모든 쓰기가 input() 으로 되묻는다(hermes_cli/mcp_config.py) — 터미널에서 돈다. `--args` 는 마지막 옵션이어야 한다
    match s.endpoint:
        case Http():
            auth = ("--auth", "oauth") if s.sign_in else ()
            return (Terminal((*_hermes_head(ctx), "mcp", "add", s.name, "--url", _url(s), *auth)),)
        case Stdio(command=command, args=args):
            return (Terminal((*_hermes_head(ctx), "mcp", "add", s.name, "--command", command, "--args", *args)),)


def _hermes_where(ctx: Ctx) -> str:
    try:
        home = hermes._home(ctx)
    except InventoryError:
        return "config.yaml"
    profile = home.name if home.parent.name == "profiles" else "default"
    return f"{ctx.label(home / 'config.yaml')} (profile {profile})"


ROUTES: dict[str, Route] = {
    "claude": Route(
        family="claude", name=claude.NAME, docs=("https://code.claude.com/docs/en/mcp",), checked=CHECKED, cli="2.1.318",
        where=lambda ctx: f"{ctx.label(claude._config_file(ctx))} (user scope)",
        add=_claude_add,
        remove=lambda ctx, s: (*_logout_first("claude", s), Run(("claude", "mcp", "remove", "-s", "user", s.name))),
        sign_in=lambda ctx, name, title: Terminal(("claude", "mcp", "login", name)),
        profile_env=("CLAUDE_CONFIG_DIR",)),
    "codex": Route(
        family="codex", name="Codex",
        docs=("https://learn.chatgpt.com/docs/extend/mcp?surface=cli", "https://learn.chatgpt.com/docs/config-file/config-reference"),
        checked=CHECKED, cli="0.166.0",
        where=lambda ctx: ctx.label((ctx.env_path("CODEX_HOME") or ctx.home / ".codex") / "config.toml"),
        add=_codex_add,
        remove=lambda ctx, s: (*_logout_first("codex", s), Run(("codex", "mcp", "remove", s.name))),
        sign_in=lambda ctx, name, title: Terminal(("codex", "mcp", "login", name)),
        profile_env=("CODEX_HOME",)),
    "grok": Route(
        family="grok", name="Grok Build", docs=("https://docs.grok.com/build/features/mcp-servers",), checked="2026-12-25", cli="2.0.25",
        where=lambda ctx: f"{ctx.label((ctx.env_path('GROK_HOME') or ctx.home / '.grok') / 'config.toml')} (user scope)",
        add=_grok_add,
        remove=lambda ctx, s: (Run(("grok", "mcp", "remove", "-s", "user", s.name)),),
        sign_in=lambda ctx, name, title: Note(
            f"Grok Build signs in to {title} the first time it uses it, or open /mcps in Grok Build and press i.")),
    "agy": Route(
        family="agy", name=agy.NAME, docs=("https://antigravity.google/docs/mcp/",), checked=CHECKED, cli="1.3.4",
        where=lambda ctx: ctx.label(_agy_file(ctx)),
        add=_agy_add,
        remove=lambda ctx, s: (Run(("agy", "mcp", "remove", s.name), lock=_agy_file(ctx)),),
        sign_in=lambda ctx, name, title: Note(
            f"Sign in to {title} in Antigravity under Agent settings > Customizations, or when it asks.")),
    "kimi": Route(
        family="kimi", name=kimi.NAME,
        docs=("https://github.com/MoonshotAI/kimi-code/blob/main/docs/en/customization/mcp.md",), checked=CHECKED, cli="2.4.1",
        where=lambda ctx: ctx.label(_kimi_file(ctx)),
        add=lambda ctx, s: (_edit(ctx, _kimi_file(ctx), ("mcpServers",), s, _json_entry(s)),),
        remove=lambda ctx, s: (_edit(ctx, _kimi_file(ctx), ("mcpServers",), s, None),),
        sign_in=lambda ctx, name, title: Note(f"In Kimi, run /mcp-config login {name} to sign in to {title}.")),
    "opencode": Route(
        family="opencode", name="OpenCode", docs=("https://opencode.ai/docs/mcp-servers/", "https://opencode.ai/docs/config/"),
        checked=CHECKED, cli="1.19.2",
        where=lambda ctx: ctx.label(_opencode_file(ctx)),
        add=lambda ctx, s: (_edit(ctx, _opencode_file(ctx), ("mcp",), s, _opencode_entry(s)),),
        remove=lambda ctx, s: (_edit(ctx, _opencode_file(ctx), _opencode_at(ctx, s.name), s, None),),
        sign_in=lambda ctx, name, title: Terminal(("opencode", "mcp", "auth", name)),
        profile_env=("OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME")),
    # `cursor` 실행 파일은 편집기 실행기라 `mcp` 하위 명령이 창을 연다 — 경로는 `cursor-agent` 에이전트에만 있다
    "cursor-agent": Route(
        family="cursor", name="Cursor Agent", docs=("https://cursor.com/docs/cli/mcp", "https://cursor.com/docs/context/mcp"),
        checked=CHECKED, cli=None,
        where=lambda ctx: ctx.label(_cursor_file(ctx)),
        add=_cursor_add,
        remove=lambda ctx, s: (_edit(ctx, _cursor_file(ctx), ("mcpServers",), s, None),),
        sign_in=lambda ctx, name, title: Terminal(("cursor-agent", "mcp", "login", name)),
        add_note="Cursor Agent asks you to approve {app} before it first uses it."),
    "hermes": Route(
        family="hermes", name=hermes.NAME,
        docs=("https://hermes-agent.nousresearch.com/docs/user-guide/features/mcp",
              "https://hermes-agent.nousresearch.com/docs/reference/cli-commands"),
        checked=CHECKED, cli="0.20.2",
        where=_hermes_where,
        add=_hermes_add,
        remove=lambda ctx, s: (Terminal((*_hermes_head(ctx), "mcp", "remove", s.name)),),
        sign_in=lambda ctx, name, title: Terminal((*_hermes_head(ctx), "mcp", "login", name)),
        profile_env=("HERMES_HOME",)),
    "gemini": Route(
        family="gemini", name=gemini.NAME,
        docs=("https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/mcp-server.md",
              "https://github.com/google-gemini/gemini-cli/blob/main/docs/reference/configuration.md"),
        checked=CHECKED, cli=None,
        where=lambda ctx: ctx.label(gemini.settings_file(ctx)),
        add=lambda ctx, s: (_edit(ctx, gemini.settings_file(ctx), ("mcpServers",), s, _json_entry(s, url_key="httpUrl")),),
        remove=lambda ctx, s: (_edit(ctx, gemini.settings_file(ctx), ("mcpServers",), s, None),),
        sign_in=lambda ctx, name, title: Note(
            f"In Gemini CLI, run /mcp auth {name} to sign in to {title}, or sign in when Gemini CLI asks.")),
}


# ── 실행 ─────────────────────────────────────────────────────────────────────

_GUARD = threading.Lock()
_writers: dict[str, threading.Lock] = {}
_files: dict[str, threading.RLock] = {}
_fresh_until: dict[str, float] = {}


@contextmanager
def _writing(agent_id: str) -> Iterator[None]:
    with _GUARD:
        lock = _writers.setdefault(agent_id, threading.Lock())
    if not lock.acquire(blocking=False):
        raise NativeError(409, BUSY)
    try:
        yield
    finally:
        lock.release()


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """한 설정 파일을 여러 에이전트가 같이 쓸 수 있다(같은 홈의 Cursor · Kimi · Antigravity 에이전트 둘).

    재진입 잠금이다 — 판정부터 명령 끝까지 쥐는 `_config_locks` 안에서 `_step` 이 같은 파일을 다시 잡아도 막히지 않는다. 다른 스레드는 기다린다.
    """
    with _GUARD:
        lock = _files.setdefault(os.path.normcase(os.path.abspath(path)), threading.RLock())
    if not lock.acquire(timeout=10):
        raise NativeError(409, BUSY)
    try:
        yield
    finally:
        lock.release()


@contextmanager
def _config_locks(ops: Iterable[Op]) -> Iterator[None]:
    """명령이 고치는 설정 파일(`Run.lock`)의 잠금을 판정 전에 잡아 명령이 끝날 때까지 쥔다.

    `agy mcp add` 는 "Add or update" 라 같은 이름을 덮어쓴다. 판정을 잠금 밖에서 하면 같은 홈을 쓰는 에이전트 둘이 둘 다 비었다고 읽고
    명령만 차례로 돌아, 나중 것이 앞의 설정을 덮어쓴다(4회차 교차 리뷰의 P2). 잠금 안에서 다시 읽으면 나중 것은 이미 들어간 앱을 본다.
    """
    paths = sorted({os.path.normcase(os.path.abspath(op.lock)) for op in ops if isinstance(op, Run) and op.lock is not None})
    with ExitStack() as stack:
        for path in paths:
            stack.enter_context(_file_lock(Path(path)))
        yield


def _local_absolute(value: str) -> bool:
    """이 PC 의 절대 경로 — 제어 문자 · UNC(`\\\\server\\share`, `//server/share`, `\\\\?\\`)는 아니다."""
    if not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return False
    if value.replace("/", "\\").startswith("\\\\"):
        return False
    return Path(value).is_absolute()


def _local_folder(value: str) -> bool:
    """폴더 선택값 — 셸 shim 이 다시 읽을 문자가 없고(260자 이하) 실제로 있는 이 PC 의 폴더."""
    return (len(value) <= 260 and not (set(value) & _FOLDER_FORBIDDEN) and _local_absolute(value)
            and Path(value).is_dir())


def _executable(program: str) -> str:
    path = harness_catalog.installed_path(program)
    if not path:
        raise NativeError(400, f"Install the official {program} command first")
    return path


def _process_env(ctx: Ctx, program: str) -> dict[str, str]:
    """명령에 넘기는 환경 — 그 에이전트의 환경(`ctx.env`, `clean_env` 위)이고, agy 와 grok 에는 자기 업데이트 끄기를 더한다(S19 · D862).

    agy 의 업데이터는 새 콘솔 창을 띄운다. 그래서 agy 를 부르는 백엔드의 모든 자리가 `cli_common.agy_env` 를 지난다(분야 10 의 "agy 는
    백엔드가 조용히 부른다"). grok 은 같은 까닭으로 `cli_common.grok_env` 를 지난다. 다른 가족에는 싣지 않는다."""
    from backend.executor.adapters.cli_common import agy_env, grok_env

    quiet = {"agy": agy_env, "grok": grok_env}.get(program)
    return quiet(dict(ctx.env)) if quiet else ctx.env


def _run(ctx: Ctx, op: Run) -> int:
    shown = " ".join(op.args[:3])
    argv = [_executable(op.args[0]), *op.args[1:]]
    try:
        proc = context.run_command(argv, env=_process_env(ctx, op.args[0]), cwd=ctx.cwd, timeout=_TIMEOUT,
                                   source="native_apps")
    except _winexec.UnsafeShimError:
        raise NativeError(400, f"Nabla can't safely run `{shown}` through its command shim") from None
    except subprocess.TimeoutExpired:
        log.warning("native app command timed out (agent=%s, program=%s, timeout=%ss)", ctx.agent_id, op.args[0], int(_TIMEOUT))
        raise CommandFailed(
            "Setup timed out. Try again.",
            diagnostic=f"`{shown}` timed out after {int(_TIMEOUT)} s",
        ) from None
    except (OSError, RuntimeError) as e:
        log.warning("native app command could not start (agent=%s, program=%s, error=%s)", ctx.agent_id, op.args[0], type(e).__name__)
        raise CommandFailed(
            "Could not run setup. Try again.",
            diagnostic=f"`{shown}` could not start: {safe.reason(e) or type(e).__name__}",
        ) from None
    if proc.returncode != 0:
        why = safe.reason(proc.stderr) or safe.reason(proc.stdout) or "no output"
        log.warning("native app command failed (agent=%s, program=%s, exit_code=%s)", ctx.agent_id, op.args[0], proc.returncode)
        raise CommandFailed(
            "Setup failed. Try again.",
            proc.returncode,
            diagnostic=f"`{shown}` exited with code {proc.returncode}: {why}",
        )
    return 0


def _unsafe(op: Edit) -> NativeError:
    return NativeError(409, f"Nabla can't safely edit {op.label}")


def _strict_object(pairs: list) -> dict:
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _no_constant(name: str) -> None:
    raise ValueError(f"non-standard JSON constant {name}")


def _load(op: Edit) -> tuple[Optional[bytes], dict]:
    """(지금 바이트, 객체). 없으면 (None, {}). 1 MB 를 넘거나 평범한 JSON 객체가 아니면(주석 · 중복 키 · NaN 포함) 거절한다."""
    try:
        if not op.path.exists():
            return None, {}
        if not op.path.is_file() or op.path.stat().st_size > _MAX_EDIT_BYTES:
            raise _unsafe(op)
        raw = op.path.read_bytes()
    except OSError:
        raise _unsafe(op) from None
    try:
        text = raw.decode("utf-8-sig")
        doc = json.loads(text, object_pairs_hook=_strict_object, parse_constant=_no_constant) if text.strip() else {}
    except ValueError:      # UnicodeDecodeError · JSONDecodeError 도 ValueError 다
        raise _unsafe(op) from None
    if not isinstance(doc, dict):
        raise _unsafe(op)
    return raw, doc


def _entry_target(spec: dict) -> Optional[str]:
    """설정 항목 하나의 표시용 대상 — 하네스마다 다른 키(`url` · `httpUrl` · `serverUrl`, 문자열 또는 목록 `command`)를 다 읽는다."""
    command = spec.get("command")
    if isinstance(command, list):
        command, args = (command[0] if command else None), command[1:]
    else:
        args = spec["args"] if isinstance(spec.get("args"), list) else []
    return safe.target(command=command, args=args, url=spec.get("url") or spec.get("httpUrl") or spec.get("serverUrl"))


def _container(op: Edit, doc: dict, *, create: bool) -> Optional[dict]:
    """서버 칸들이 든 객체(`mcpServers` · `mcp`). 없으면 `create` 일 때 만들고 아니면 None. 객체가 아니면 고치지 않는다."""
    node = doc
    for key in op.container:
        child = node.get(key)
        if child is None:
            if not create:
                return None
            child = node[key] = {}
        if not isinstance(child, dict):
            raise _unsafe(op)
        node = child
    return node


def _apply(op: Edit, doc: dict) -> bool:
    """읽은 객체에 그 서버 칸 하나를 넣거나 뺀다. 바꾼 것이 없으면 False."""
    node = _container(op, doc, create=op.value is not None)
    if op.value is None:
        if node is None or op.name not in node:
            return False
        current = node[op.name]
        if not isinstance(current, dict) or _key(_entry_target(current)) != op.expect:
            raise NativeError(409, f"{op.label} has a different server named {op.name}")
        del node[op.name]
        return True
    if op.name in node:
        raise NativeError(409, f"{op.label} already has a server named {op.name}")
    node[op.name] = op.value
    return True


def _raw(op: Edit) -> Optional[bytes]:
    try:
        return op.path.read_bytes() if op.path.exists() else None
    except OSError:
        raise _unsafe(op) from None


def _mode(op: Edit) -> int:
    """다시 쓸 때의 권한 비트 - 지금 파일의 것을 그대로 둔다(0600 인 파일이 0644 로 넓어지지 않게). Windows 에서는 쓰지 않는 값이다."""
    try:
        return stat.S_IMODE(op.path.stat().st_mode)
    except OSError:
        return _OWNER_ONLY


def apply_edit(op: Edit) -> bool:
    """잠금 안에서 읽고 고친다. 바꾼 것이 있으면 True. 다른 키는 그대로 두고 지금 파일의 권한을 지키며, 앞 파일은 소유자만 읽는
    `<파일>.nabla.bak` 에 남긴다. 새 파일도 소유자만 읽는다.

    잠금은 Nabla 안의 쓰기만 줄 세운다 - 그 에이전트 CLI 가 읽기와 쓰기 사이에 같은 파일을 저장할 수 있다. 그래서 쓰기 직전에 다시 읽어
    처음 읽은 바이트와 다르면 새 내용에서 다시 고친다(`_EDIT_ATTEMPTS` 번까지, 그래도 바뀌면 409). 마지막 대조와 교체 사이의 틈은 남는다.
    """
    with _file_lock(op.path):
        for _ in range(_EDIT_ATTEMPTS):
            before, doc = _load(op)
            if not _apply(op, doc):
                return False
            if _raw(op) != before:
                continue
            if before is None:
                atomic_io.write_json(op.path, doc, mode=_OWNER_ONLY)
            else:
                mode = _mode(op)
                atomic_io.write_bytes(op.path.with_name(op.path.name + ".nabla.bak"), before, mode=_OWNER_ONLY)
                atomic_io.write_json(op.path, doc, mode=mode)
            return True
    raise NativeError(409, f"{op.label} kept changing while Nabla edited it. Try again")


def _file_holds(op: Edit) -> bool:
    """빼기의 편집 단계가 고칠 파일의 그 칸에 이 앱의 항목이 있는가. 못 읽으면 False 다(빼기를 내밀지 않는다)."""
    try:
        _, doc = _load(op)
        node = _container(op, doc, create=False)
    except NativeError:
        return False
    entry = node.get(op.name) if node is not None else None
    return isinstance(entry, dict) and _key(_entry_target(entry)) == op.expect


def _place(ctx: Ctx, route: Route, server: NativeServer, servers: list[Server]) -> Placement:
    """`classify` 에 한 가지를 더한다: 파일을 고치는 경로에서 인벤토리가 본 항목이 Nabla 가 고칠 그 파일에 없으면(OpenCode 의
    `OPENCODE_CONFIG` · 프로젝트 파일처럼 합쳐 읽은 다른 설정 층) Nabla 는 그것을 빼지 못하므로 `elsewhere` 다."""
    placement = classify(server.name, server.key, servers)
    if placement.state != "added":
        return placement
    edit = next((op for op in route.remove(ctx, server) if isinstance(op, Edit)), None)
    if edit is not None and not _file_holds(edit):
        return Placement("elsewhere", placement.name, placement.server)
    return placement


def _step(ctx: Ctx, op: Run | Edit) -> Optional[int]:
    """한 단계를 실행한다. Run 은 종료 코드(0), Edit 은 None. 고치는 파일을 밝힌 Run 은 그 파일의 잠금 안에서 돈다."""
    if isinstance(op, Run):
        if op.lock is None:
            return _run(ctx, op)
        with _file_lock(op.lock):
            return _run(ctx, op)
    apply_edit(op)
    return None


def _servers(ctx: Ctx, route: Route) -> list[Server]:
    """쓰기 전후의 판정용 — 캐시를 거치지 않고 그 하네스의 수집기로 설정 층을 새로 읽는다."""
    try:
        return list(harness_inventory.module_for(ctx.family).mcp(ctx))
    except InventoryError as e:
        raise NativeError(502, f"Nabla couldn't read {route.name}'s apps: {e}") from None
    except Exception as e:      # 벤더 출력이 판마다 바뀌는 경계다 — 이유는 형 이름만
        log.warning("native apps: reading %s failed with %s", ctx.family, type(e).__name__)
        raise NativeError(502, f"Nabla couldn't read {route.name}'s apps ({type(e).__name__})") from None


def _clean_env() -> dict[str, str]:
    from backend.executor.adapters.cli_common import clean_env

    return clean_env()


def _login_plan(ctx: Ctx, route: Route, op: Terminal, label: str) -> agent_login.LoginPlan:
    """`agent_login.plan` 과 같은 모양 — 고정 argv(경로 표 · 카탈로그 · 검증한 선택값), `clean_env` + 검증한 프로필 폴더, 홈 작업 폴더.

    다른 점 하나: 펴지 못하는 cmd shim 은 띄우지 않는다. 로그인 표와 달리 argv 에 카탈로그 URL · 폴더가 실려 cmd.exe 에 넘길 수 없다.
    """
    argv, env = opencode_cli.launch([_executable(op.args[0]), *op.args[1:]], _clean_env())
    if Path(argv[0]).suffix.lower() in {".cmd", ".bat"}:
        direct = _winexec.unwrap(argv)
        if not direct:
            raise NativeError(400, f"Nabla can't safely open `{op.args[0]}` in a terminal")
        argv = direct
    for name in route.profile_env:
        value = ctx.env.get(name)
        if value is None:
            continue
        if not _local_absolute(value):
            raise NativeError(400, "This agent's profile folder must be an absolute local path")
        env[name] = value
    return agent_login.LoginPlan(agent_id=ctx.agent_id, vendor=route.family, argv=tuple(argv), cwd=Path.home(), env=env,
                                 label=label, registration_version=repository_edit.version_of(ctx.doc))


@dataclass(frozen=True)
class Pending:
    """터미널에서 사람이 마칠 단계 — 라우트가 이벤트 루프 위에서 `open_terminal` 로 연다(세션이 그 루프를 잡아야 화면이 흐른다)."""

    kind: str           # 감사 종류
    app: str
    family: str
    plan: agent_login.LoginPlan


def _record(kind: str, *, agent_id: str, app: str, family: str, ops: str, result: str, code: Optional[int] = None) -> None:
    """감사 · 로그에는 id 와 종류만 싣는다 — argv 값 · 파일 내용 · CLI 출력은 싣지 않는다."""
    detail = {"agent_id": agent_id, "app": app, "family": family, "op": ops, "result": result}
    if code is not None:
        detail["exit_code"] = code
    action = {"apps.native_add": "App add", "apps.native_remove": "App removal", "apps.native_sign_in": "App sign-in"}[kind]
    outcome = {"added": "finished", "removed": "finished", "failed": "failed", "opened": "opened in a terminal"}[result]
    audit.record(kind, f"{action} in the agent's own settings {outcome}", detail=detail)
    log.info("native apps: %s %s %s via %s: %s (exit %s)", kind, family, app, ops, result, code)


def _ops_word(ops: Iterable[Op]) -> str:
    return "+".join(op.kind for op in ops)


# ── 공개 동작 ────────────────────────────────────────────────────────────────


def _route_of(doc: dict) -> tuple[Optional[str], Optional[Route], Optional[str]]:
    """(인벤토리 하네스 이름, 경로, 지원하지 않는 까닭). 특화 에이전트는 길이 없다 - 그 길은 기반 계정의 CLI 설정을 고쳐 그 계정의 모든 에이전트에
    퍼진다. 특화 에이전트의 앱은 그 에이전트의 앱 다리(`app_connections`)로만 잇는다(`harness_inventory.SPECIALIZED`)."""
    if harness_inventory.is_specialized(doc):
        return None, None, harness_inventory.SPECIALIZED
    if (doc.get("engine") or {}).get("wsl_distro"):
        return None, None, "Agents that run inside WSL aren't supported yet"
    family = harness_inventory.family_of(doc)
    if family is None and doc.get("runtime") not in ("cli", "dsh"):
        return None, None, "This agent is a model endpoint without a tool of its own"
    route = ROUTES.get(family) if family else None
    return family, route, None if route else NO_ROUTE


def unusable_apps(doc: dict) -> dict[str, str]:
    """이 에이전트의 자기 설정에 넣을 수 없는 앱 `{앱: 까닭}`. 설정을 읽지 않고 안다."""
    _, route, reason = _route_of(doc)
    apps = [*app_catalog.list_apps(), *app_directory.list_apps()]
    if route is None:
        return {app["id"]: reason for app in apps}
    return {app["id"]: app.get("native_unavailable") or NOT_OFFERED for app in apps if offer_for(app, route.family) is None}


def _agent(agent_id: str) -> dict:
    doc = roster.get_agent(agent_id)
    if doc is None:
        raise NativeError(404, "Agent not found")
    return doc


def _target(agent_id: str, app_id: str) -> tuple[dict, Route, Offer]:
    doc = _agent(agent_id)
    _, route, reason = _route_of(doc)
    if route is None:
        raise NativeError(400, reason or NO_ROUTE)
    app = app_catalog.get(app_id) or app_directory.get(app_id)
    if app is None:
        raise NativeError(404, "App not found")
    offer = offer_for(app, route.family)
    if offer is None:
        raise NativeError(400, app.get("native_unavailable") or NOT_OFFERED)
    return doc, route, offer


_REFUSALS = {
    ("plugin", False): "A plugin in {agent} already adds {app}",
    ("elsewhere", False): "{app} is already in {agent} as {name}",
    ("conflict", False): "{agent} already has a different server named {name}",
    ("plugin", True): "A plugin in {agent} adds {app}, so Nabla can't remove it",
    ("elsewhere", True): "{app} is in {agent} as {name}, so Nabla won't remove it",
    ("conflict", True): "{agent} has a different server named {name}, so Nabla won't remove it",
}


def _refusal(placement: Placement, offer: Offer, route: Route, *, removing: bool = False) -> NativeError:
    text = _REFUSALS[(placement.state, removing)]
    return NativeError(409, text.format(agent=route.name, app=offer.title, name=placement.name))


def _agent_name(doc: dict) -> str:
    return str(doc.get("name") or doc.get("id") or "")


def add(agent_id: str, app_id: str, options: object = None) -> dict | Pending:
    """앱을 그 에이전트 설정에 넣는다. 끝나면 새 보기, 터미널 단계면 `Pending`. 이미 들어 있으면 아무것도 하지 않고 보기를 낸다."""
    doc, route, offer = _target(agent_id, app_id)
    server = offer.server(offer.values(options))
    with _writing(agent_id), harness_inventory.context_for(doc, "native-apps") as ctx, \
            _config_locks((*route.add(ctx, server), *route.remove(ctx, server))):
        placement = _place(ctx, route, server, _servers(ctx, route))
        if placement.state not in ("available", "added"):
            raise _refusal(placement, offer, route)
        if placement.state == "available":
            ops = route.add(ctx, server)
            if isinstance(ops[0], Terminal):
                harness_inventory.invalidate(agent_id)
                return Pending("apps.native_add", offer.app, route.family,
                               _login_plan(ctx, route, ops[0], f"Add {offer.title} · {_agent_name(doc)}"))
            _execute("apps.native_add", ctx, route, offer.app, ops)
    return view(agent_id)


def remove(agent_id: str, app_id: str) -> dict | Pending:
    """앱을 그 에이전트 설정에서 뺀다. 없으면 아무것도 하지 않는다. 같은 이름이 다른 서버면(또는 플러그인 · 다른 이름이면) 409."""
    doc, route, offer = _target(agent_id, app_id)
    server = offer.server(offer.preview_values())
    with _writing(agent_id), harness_inventory.context_for(doc, "native-apps") as ctx, \
            _config_locks((*route.add(ctx, server), *route.remove(ctx, server))):
        placement = _place(ctx, route, server, _servers(ctx, route))
        if placement.state not in ("available", "added"):
            raise _refusal(placement, offer, route, removing=True)
        if placement.state == "added":
            ops = route.remove(ctx, server)
            if isinstance(ops[0], Terminal):
                harness_inventory.invalidate(agent_id)
                return Pending("apps.native_remove", offer.app, route.family,
                               _login_plan(ctx, route, ops[0], f"Remove {offer.title} · {_agent_name(doc)}"))
            _execute("apps.native_remove", ctx, route, offer.app, ops, gone=server)
    return view(agent_id)


def _execute(kind: str, ctx: Ctx, route: Route, app: str, ops: tuple[Op, ...], gone: Optional[NativeServer] = None) -> None:
    """Run · Edit 단계를 차례로 돌린다. 빼기(`gone`)의 단계가 실패하면 설정을 다시 읽어 이미 없으면 끝난 것으로 본다."""
    word, code = _ops_word(ops), None
    try:
        for op in ops:
            assert isinstance(op, (Run, Edit))
            try:
                code = _step(ctx, op)
            except CommandFailed as failure:
                code = failure.code
                if isinstance(op, Run) and op.optional:
                    continue
                if gone is None or _still_there(ctx, route, gone):
                    raise
                break
    except CommandFailed as failure:
        _record(kind, agent_id=ctx.agent_id, app=app, family=route.family, ops=word, result="failed", code=failure.code)
        raise
    finally:
        harness_inventory.invalidate(ctx.agent_id)       # 앞 단계가 이미 썼을 수 있다
    _record(kind, agent_id=ctx.agent_id, app=app, family=route.family, ops=word,
            result="added" if kind == "apps.native_add" else "removed", code=code)


def _still_there(ctx: Ctx, route: Route, server: NativeServer) -> bool:
    try:
        return _place(ctx, route, server, _servers(ctx, route)).state == "added"
    except NativeError:
        return True


def sign_in(agent_id: str, app_id: str) -> str | Pending:
    """그 에이전트의 공식 로그인 — 안내 한 줄(`str`)이거나 터미널 단계(`Pending`). 터미널은 앱이 들어 있을 때만 연다."""
    doc, route, offer = _target(agent_id, app_id)
    if not offer.sign_in:
        raise NativeError(400, f"{offer.title} doesn't need a sign-in")
    server = offer.server(offer.preview_values())
    with harness_inventory.context_for(doc, "native-apps") as ctx:
        op = route.sign_in(ctx, server.name, offer.title)
        if isinstance(op, Note):
            return op.text
        assert isinstance(op, Terminal)
        with _writing(agent_id):
            if _place(ctx, route, server, _servers(ctx, route)).state != "added":
                raise NativeError(409, f"Add {offer.title} to {route.name} first")
            return Pending("apps.native_sign_in", offer.app, route.family,
                           _login_plan(ctx, route, op, f"Sign in to {offer.title} · {_agent_name(doc)}"))


def open_terminal(pending: Pending, *, cols: Optional[int] = None, rows: Optional[int] = None,
                  loop: Optional[asyncio.AbstractEventLoop] = None) -> dict:
    """이벤트 루프를 넘겨 스레드에서 부른다. 그 에이전트의 앞선 로그인 세션은 닫힌다."""
    result = "failed"
    try:
        session = agent_login.start(pending.plan, cols=cols, rows=rows, **({"loop": loop} if loop is not None else {}))
        result = "opened"
    finally:
        _record(pending.kind, agent_id=pending.plan.agent_id, app=pending.app, family=pending.family, ops="terminal",
                result=result)
    _fresh_until[pending.plan.agent_id] = time.monotonic() + _READ_THROUGH
    return {**session.info(), "opened": True}


def check(agent_id: str) -> dict:
    """연결 확인(서버를 실제로 띄운다)을 돌린 뒤의 보기."""
    try:
        harness_inventory.check(agent_id)
    except KeyError:
        raise NativeError(404, "Agent not found") from None
    except harness_inventory.NoLiveCheck as e:
        raise NativeError(400, str(e)) from None
    return view(agent_id)


# ── 보기 ─────────────────────────────────────────────────────────────────────


def _shown(args: Iterable[str]) -> str:
    return " ".join(f'"{a}"' if not a or any(c.isspace() for c in a) else a for a in args)


def _preview(ops: tuple[Op, ...]) -> str:
    """서버가 실제로 돌릴 argv 로 짓는 표시 문자열 — 여러 단계는 ", then " 으로 잇는다."""
    parts = []
    for op in ops:
        match op:
            case Edit(label=label):
                parts.append(f"Edits {label}")
            case Run(args=args) | Terminal(args=args):
                parts.append(_shown(args))
            case Note(text=text):
                parts.append(text)
    return ", then ".join(parts)


def _sign_in_json(op: Op) -> dict:
    if isinstance(op, Note):
        return {"kind": "note", "preview": None, "note": op.text}
    assert isinstance(op, Terminal)
    return {"kind": "terminal", "preview": _shown(op.args), "note": None}


def _unavailable(app: str, reason: str) -> dict:
    return {"app": app, "state": "unavailable", "name": app, "reason": reason, "sign_in": None, "status": None,
            "detail": None, "plugin": None, "options": [], "add": None, "remove": None, "docs": []}


def _plugin(placement: Placement) -> Optional[str]:
    """plugin 줄의 플러그인 이름 — 수집기의 출처 글 `plugin <이름>` 에서 읽는다."""
    if placement.state != "plugin" or placement.server is None:
        return None
    return (placement.server.source or "").partition(" ")[2] or None


def _status(placement: Placement, live: Mapping[str, dict]) -> tuple[Optional[str], Optional[str]]:
    """added 는 마지막 연결 확인(있고 판정이 났으면)이, 없으면 설정 층이 정한다."""
    server = placement.server
    if placement.state != "added" or server is None:
        return None, None
    checked = live.get(placement.name)
    if checked and checked.get("status") not in (None, "unknown"):
        return checked["status"], checked.get("detail")
    return server.status, server.detail


def _row(ctx: Ctx, route: Route, app: dict, servers: list[Server], live: Mapping[str, dict], unread: Optional[str]) -> dict:
    """앱 한 줄. `unread` 는 설정을 못 읽은 까닭이다 - 그때는 빈 설정으로 판정하지 않고(넣은 앱을 `available` 로 그리지 않게) 내놓지 않는다."""
    offer = offer_for(app, route.family)
    if offer is None:
        return _unavailable(app["id"], app.get("native_unavailable") or NOT_OFFERED)
    if unread:
        return _unavailable(offer.app, unread)
    server = offer.server(offer.preview_values())
    placement = _place(ctx, route, server, servers)
    adding, removing = route.add(ctx, server), route.remove(ctx, server)
    status, detail = _status(placement, live)
    return {"app": offer.app, "state": placement.state, "name": placement.name, "reason": None,
            "sign_in": _sign_in_json(route.sign_in(ctx, server.name, offer.title)) if offer.sign_in else None,
            "status": status, "detail": detail, "plugin": _plugin(placement), "options": [o.to_json() for o in offer.options],
            "add": {"kind": adding[0].kind, "preview": _preview(adding), "downloads": offer.downloads,
                    # 터미널로 넣는 OAuth 앱은 그 명령이 로그인까지 한다(codex · hermes) — 화면이 로그인을 또 열지 않게
                    "signs_in": offer.sign_in and isinstance(adding[0], Terminal),
                    "note": route.add_note.format(app=offer.title) if route.add_note else None},
            "remove": {"kind": removing[0].kind, "preview": _preview(removing)},
            "docs": list(offer.docs)}


def _isolation(ctx: Ctx) -> Optional[str]:
    """격리 모드 실행에서 이 앱들이 어떻게 되는가 - `strips`(개인 MCP 를 걷는다) · `keeps`(격리여도 싣는다) · None(상속 모드)."""
    if not ctx.isolated:
        return None
    return "strips" if harness_inventory.strips_mcp(ctx) else "keeps"


def view(agent_id: str) -> dict:
    """에이전트 하나의 앱 보기 — 앱마다 상태 · 미리보기. 설정 층은 인벤토리 캐시를 쓴다. 없는 에이전트면 404."""
    doc = _agent(agent_id)
    family, route, reason = _route_of(doc)
    apps = [*app_catalog.list_apps(), *app_directory.list_apps()]
    if route is None:
        return {"agent_id": agent_id, "supported": False, "family": family, "harness_name": None, "reason": reason,
                "route": None, "isolated": False, "isolation": None,
                "live": {"available": False, "checked_at": None, "error": None}, "error": None,
                "apps": [_unavailable(app["id"], reason or NO_ROUTE) for app in apps]}
    if time.monotonic() < _fresh_until.get(agent_id, 0.0):
        harness_inventory.invalidate(agent_id, live=False)
    try:
        # 플러그인 목록은 쓰지 않는다 - 기다리지 않는다(`inventory` 의 plugins=False)
        body = harness_inventory.inventory(agent_id, plugins=False)
    except KeyError:
        raise NativeError(404, "Agent not found") from None
    listing = body.get("mcp") or {}
    servers = [Server.from_json(item) for item in listing.get("items") or ()]
    live = body.get("live")
    checked = {item["name"]: item for item in (live or {}).get("items") or ()}
    error = listing.get("error")
    unread = f"Nabla couldn't read {route.name}'s settings" if error else None
    with harness_inventory.context_for(doc, "native-apps") as ctx:
        rows = [_row(ctx, route, app, servers, checked, unread) for app in apps]
        where = route.where(ctx)
        isolation = _isolation(ctx)
    return {"agent_id": agent_id, "supported": True, "family": route.family, "harness_name": route.name, "reason": None,
            "route": {"name": route.name, "docs": list(route.docs), "checked": route.checked, "cli": route.cli, "where": where},
            "isolated": bool(body.get("isolated")), "isolation": isolation,
            # 연결 확인이 실패해도(시간 초과 · 명령 오류) 인벤토리는 예외 대신 `error` 를 적는다 - 화면까지 넘긴다
            "live": {"available": live is not None, "checked_at": (live or {}).get("checked_at"), "error": (live or {}).get("error")},
            "error": error, "apps": rows}
