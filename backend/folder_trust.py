"""프로젝트 폴더가 스스로 시작하는 것과 그에 대한 사람의 답(D890) - 채팅 엔진, 팀, 스웜, 루틴이 같은 답을 읽는다.

코딩 에이전트는 작업 폴더의 설정에 적힌 훅, MCP 서버, 플러그인을 시작한다. 내려받은 저장소를 열기만 해도 그 저장소가 고른 프로그램이 이 PC 에서 돌고,
`env` 칸은 사람의 키를 실은 요청을 다른 주소로 보낸다. 벤더마다 묻는 규칙이 다르고 Chat 은 그 물음이 없는 길로 띄운다. 그래서 Nabla 가 한 규칙으로 한 번 묻는다.

- **찾기** (`look`). 어느 에이전트가 어느 자리의 어느 파일을 읽는지는 `_ROWS` 다. 진짜 프로그램으로 쟀다(2026-12-28, 표는 D890). 파일을 읽기만 하고 아무것도 띄우지 않는다.
  읽지 못한 파일(깨짐, 너무 큼, 다른 컴퓨터로 가는 링크)도 하나의 찾은 것이다. 모르면 묻고, 내용을 모르거나 화면에 다 싣지 못한 것은 믿을 수 없다.
- **답의 단위** 는 찾은 것 하나다. 묻는 것은 폴더에 한 번이고, 답은 그때 보인 것 모두에 적힌다(`answer`). 지문은 자리, 종류, 이름, 내용에서 뜬다. 설정이 바뀌면 그 하나가
  답 없는 것이 되어 다시 묻고, 서식이나 다른 줄이 바뀐 것은 묻지 않는다. 지문은 설정에 적힌 글까지다. 그 글이 부르는 스크립트의 내용은 들지 않는다.
- **답의 자리** 는 프로젝트의 본 폴더다. 그 저장소가 만든 worktree 는 같은 답을 쓴다. 그렇다고 적힌 `.git` 파일만으로는 아니고, 본 저장소가 그 worktree 를 되짚어 가리켜야 한다.
- **상태** (`states`) 는 넷이다. `none` 은 그 에이전트가 시작할 것이 없다, `trusted` 는 모두 믿었다, `without` 은 답이 다 있고 하나라도 "없이" 다, `ask` 는 답이 없는 것이 있다.
  `ask` 는 어디서나 `without` 처럼 띄운다. 벤더의 프로그램 안에서 준 믿음은 답이 아니다.
- **사람의 홈과 그 위** 는 보지 않는다. 거기의 설정은 프로젝트의 것이 아니라 사람의 것이다.
- **저장소** 는 `config/folder-trust.json`(이 PC 의 사실)이다. 답은 이 PC 의 사람만 한다. 그 문은 라우트가 쥔다(`backend/chat_engine_api.py`).
- **팀, 스웜, 루틴** 에는 물을 사람이 없다. 어댑터마다 띄우기 직전에 `left_out` 을 묻는다. 믿지 않은 프로젝트에서는 그 설정 없이 띄우고, 그럴 길이 없는 에이전트는 시작하지 않는다.
  프로젝트가 막아 둔 것까지 함께 빠지면 권한이 넓어지므로, 어댑터가 그 파일을 읽어(`settings`) 막는 칸만 옮긴다.
"""
from __future__ import annotations

import fnmatch
import hashlib
import itertools
import json
import os
import re
import stat
import time
import tomllib
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, NamedTuple, Optional

import yaml

from backend import atomic_io, filelock, harness_capabilities, opencode_cli, safepath, storage
from backend.accounts import store as accounts

#: 답을 가르는 에이전트. `claude-built` 은 Nabla 로 지은 에이전트(프로젝트의 MCP 서버를 쓰지 않는다), `other` 는 아직 재지 않은 에이전트다 - 알려진 파일이면 모두 제 것으로 본다.
AGENTS = ("claude", "claude-built", "codex", "opencode", "antigravity", "gemini", "grok", "kimi", "hermes", "other")
STATES = ("none", "trusted", "without", "ask")
KINDS = ("hook", "server", "plugin", "tool", "helper", "environment", "provider", "sharing", "setting", "rules", "unreadable")

STORE_FILE = "folder-trust.json"
STORE_SCHEMA = 1
MAX_SETTINGS = 1024 * 1024               # 설정 파일 하나
MAX_YAML = 64 * 1024                     # YAML 은 느리다
MAX_DOTS = 20_000_000                    # TOML 의 점 - 줄마다 든 수의 제곱을 모두 더한 값. 파서의 시간이 그만큼 는다
MAX_WALK = 20_000                        # 폴더 하나에서 보는 파일
MAX_NAMES = 200_000                      # 이름만 보고 마크다운 파일만 여는 폴더에서 세는 파일
MAX_SECONDS = 3.0                        # 한 번 보는 데 쓰는 시간. 엔진은 답을 5초 기다린다
MAX_DEPTH = 64                           # YAML 의 겹친 괄호와 TOML 의 점 - 깊은 글은 파서의 시간이 길이의 제곱으로 는다
MAX_THINGS = 400                         # 한 폴더에서 하나씩 보이는 것
SHOWN = 20_000                           # 화면에 싣는 글 하나. 넘으면 잘라 싣고, 다 보이지 않은 것은 믿을 수 없다
MAX_SHOWN = 400_000                      # 한 폴더에서 화면에 싣는 글 모두
MAX_INSTRUCTIONS = 32 * 1024             # 대신 건네는 지시 파일. Codex 의 기본과 같다
KEEP_FOLDERS = 1000
KEEP_ANSWERS = 1000

HERE, TOP, REPO, UP = "here", "top", "repo", "up"         # 작업 폴더, 저장소의 꼭대기, 그 사이 모두, 위의 모든 폴더


class FolderTrustError(RuntimeError):
    """답을 읽거나 적을 수 없다. 화면에 그대로 가는 문장을 `detail` 에 담는다. `status` 와 `code` 는 라우트의 답이다."""

    def __init__(self, detail: str, status: int = 503, code: str = "unavailable") -> None:
        super().__init__(detail)
        self.detail, self.status, self.code = detail, status, code


NO_FOLDER = "Nabla could not find this folder on this computer."
CHANGED = "These settings changed while the question was open. Look at them again."
NOT_SAVED = "Nabla could not save your answer. Try again."
STORE_BROKEN = f"Nabla could not read config/{STORE_FILE}. Fix or remove it, then try again."

#: 물을 사람이 없는 자리(팀, 스웜, 루틴)의 한 걸음이 그 설정 없이 돌 때 run 페이지에 남기는 한 줄
LEFT_OUT = {"without": "This project's programs were left out",
            "ask": "This project's programs were left out until someone trusts them in Chat"}
#: 그렇게 띄울 수 없을 때의 거절. 모두 "trust the project in Chat" 을 담는다 - 사람이 답하기 전에는 몇 번을 해도 같아서 러너가 그 말을 보고 되풀이하지 않는다
#: (`executor.failure.is_trust_refusal`)
NO_WAY = "This agent can't leave out this project's programs. Trust the project in Chat or pick another agent."
NO_WINDOW = "{name}'s terminal can't leave out this project's programs. Trust the project in Chat, or set Run mode to Background."
TOO_OLD = "Update {name} to {since} or later, or trust the project in Chat."
ITSELF = "{name} itself trusts this project. Trust the project in Chat too, or pick another agent."
UNREAD = "Nabla could not read {what}. Fix it, or trust the project in Chat."
NO_VERSION = "Nabla could not read {name}'s version. Try again, or trust the project in Chat."


class _Unreadable(Exception):
    """있는데 읽지 못한 것. 글은 화면에 싣는 까닭이다. `mark` 는 바뀐 것을 알아볼 값이다 - 그래도 무엇이 들었는지는 모르므로 믿을 수는 없다."""

    def __init__(self, why: str, mark: Any = None) -> None:
        super().__init__(why)
        self.why, self.mark = why, mark


class Row(NamedTuple):
    """설정의 한 곳에서 찾은 것. `content` 는 지문에 든다. `idle` 은 저 혼자서는 아무것도 시작하지 않는 것이다 - 다른 것이 있을 때 함께 보인다."""

    kind: str
    name: str
    said: str
    content: Any
    idle: bool = False
    known: bool = True                   # 내용을 안다. 모르거나 화면에 다 싣지 못하면 믿을 수 없다


@dataclass(frozen=True)
class Thing:
    """찾은 것 하나. `key` 가 지문이고, `file` 과 `name` 과 `what` 은 화면의 글이다(`what` 은 비밀을 가린 명령이나 주소)."""

    key: str
    kind: str
    file: str
    name: str
    what: str
    agents: frozenset[str]
    idle: bool
    known: bool


@dataclass(frozen=True)
class Look:
    folder: Path
    project: str                         # 답의 자리
    things: tuple[Thing, ...]
    roots: tuple[Path, ...]              # 에이전트가 이 폴더의 믿음을 적어 두었을 수 있는 폴더 - 작업 폴더부터 저장소의 꼭대기까지와, 이 worktree 를 만들었다는 저장소


# ── 폴더 ────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Place:
    cwd: Path
    base: Path                           # 안의 자리를 재는 곳 - 저장소의 꼭대기, 저장소가 아니면 작업 폴더
    main: Path                           # 답의 자리 - worktree 면 그것을 만든 저장소의 꼭대기
    local: Optional[Path]                # macOS 와 Linux 의 Claude Code 가 `.claude/settings.local.json` 을 읽는 폴더
    folders: tuple[tuple[Path, frozenset[str]], ...]       # 볼 폴더와, 거기까지 닿는 거리
    roots: tuple[Path, ...]


def _norm(path: Path) -> str:
    return os.path.normcase(str(path))


def _lstat(path: Path) -> Optional[os.stat_result]:
    try:
        return path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError):
        raise _Unreadable("Nabla could not open it.") from None


def _present(path: Path) -> bool:
    try:
        return _lstat(path) is not None
    except _Unreadable:
        return True


def _is_link(info: os.stat_result) -> bool:
    """심볼릭 링크와 Windows 의 junction. OneDrive 가 비워 둔 파일은 링크가 아니다."""
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)


def _reach(base: Path, name: str) -> Optional[tuple[Path, Optional[str]]]:
    """`base` 아래 `name` 이 있으면 (읽을 자리, 링크를 지났으면 그 대상). 다른 컴퓨터로 가는 링크는 열지 않는다 - 열어 보기만 해도 그 컴퓨터에 로그인한다."""
    path, linked = base, False
    for part in name.split("/"):
        path = path / part
        info = _lstat(path)
        if info is None:
            return None
        if _is_link(info):
            linked = True
            if accounts.leads_to_network(path):
                raise _Unreadable("It is on another computer.")
    if not linked:
        return path, None
    try:
        real = safepath._resolved(path)
    except (OSError, RuntimeError, ValueError):
        raise _Unreadable("Nabla could not open it.") from None
    return (real, str(real)) if _lstat(real) is not None else None


def _pointer(path: Path, prefix: str = "") -> Optional[Path]:
    """git 이 한 줄로 적어 둔 경로(`.git` 파일의 `gitdir:`, `commondir`, `gitdir`). 상대 경로는 그 파일 옆에서 푼다. git 은 이 파일을 링크로 만들지 않는다."""
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        with path.open("rb") as file:
            text = file.read(4096).decode("utf-8").strip()
    except (OSError, ValueError):
        return None
    said = text[len(prefix):].strip()
    if not text.startswith(prefix) or not said or "\x00" in said or safepath.network_path(said):
        return None
    target = Path(os.path.normpath(path.parent / said))
    return None if accounts.leads_to_network(target) else target


def _checkout(top: Path) -> tuple[Path, bool]:
    """그 worktree 를 만들었다는 저장소의 꼭대기와, 그 저장소도 이 폴더를 제 worktree 로 아는지. 되짚지 않으면 남의 폴더가 믿은 저장소의 worktree 인 척한다."""
    gitdir = _pointer(top / ".git", "gitdir:")
    common = _pointer(gitdir / "commondir") if gitdir is not None else None
    if gitdir is None or common is None or common.name != ".git":
        return top, True
    back = _pointer(gitdir / "gitdir")
    try:
        main = safepath._resolved(common.parent)
        known = (back is not None and _norm(safepath._resolved(back)) == _norm(safepath._resolved(top / ".git"))
                 and _norm(safepath._resolved(gitdir.parent)) == _norm(main / ".git" / "worktrees"))
        return main, known
    except (OSError, RuntimeError, ValueError):
        return top, True


def _no_folder() -> FolderTrustError:
    return FolderTrustError(NO_FOLDER, 404, "not_found")


def where(folder: str | Path) -> Place:
    text = os.fspath(folder)
    if not text.strip() or "\x00" in text or not Path(text).is_absolute():
        raise _no_folder()
    try:
        cwd = safepath._resolved(Path(text))
        if not cwd.is_dir():
            raise _no_folder()
        home = safepath._resolved(Path.home())
        # 링크를 지나 들어온 폴더면 에이전트는 적힌 길의 위를 보기도 하고 진짜 길의 위를 보기도 한다
        written = Path(os.path.normpath(text))
        above = [safepath._resolved(at) for at in written.parents] if _norm(written) != _norm(cwd) else []
    except FolderTrustError:
        raise
    except (OSError, RuntimeError, ValueError):
        raise _no_folder() from None
    line = (cwd, *cwd.parents)
    mine = {_norm(at) for at in (home, *home.parents)}
    folders: dict[str, Path] = {}
    for way in (line, above):
        for at in way:
            if _norm(at) in mine:
                break
            folders.setdefault(_norm(at), at)
    git = next((at for at in line if _present(at / ".git")), None)
    top = git if git is not None and _norm(git) in folders else None
    inside = {_norm(at) for at in (line[:line.index(git) + 1] if git is not None else line[:1])}
    # 저장소의 꼭대기가 사람의 홈이거나 그 위면, 꼭대기만 보는 에이전트가 읽는 것은 사람의 것이다
    ends = _norm(top or cwd) if top is not None or git is None else ""
    seen = tuple((at, frozenset({UP, *([HERE] if at is cwd else []), *([REPO] if key in inside else []), *([TOP] if key == ends else [])}))
                 for key, at in folders.items())
    main, known = _checkout(top) if top is not None else (cwd, True)
    roots = dict.fromkeys((*(at for at in line if _norm(at) in inside), main))
    return Place(cwd, top or cwd, main if known else (top or cwd), main if top is not None and _norm(main) != _norm(home) else None, seen, tuple(roots))


# ── 파일 읽기 ───────────────────────────────────────────────────────────────────
def _bytes(path: Path, limit: int) -> bytes:
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise _Unreadable("It is not a plain file.")
        if info.st_size > limit:
            raise _Unreadable("It is too large to read.", [info.st_size, info.st_mtime_ns])
        with path.open("rb") as file:
            return file.read(limit)
    except OSError:
        raise _Unreadable("Nabla could not open it.") from None


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _in_time(until: float) -> None:
    if time.monotonic() > until:
        raise _Unreadable("It takes too long to read.")


def _code(path: Path, until: float) -> str:
    """코드 파일 하나의 지문. 끝까지 읽는다 - 크기와 바뀐 때가 같은 다른 파일을 놓아둘 수 있다."""
    digest = hashlib.sha256()
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise _Unreadable("It is not a plain file.")
        with path.open("rb") as file:
            while piece := file.read(1024 * 1024):
                _in_time(until)
                digest.update(piece)
    except OSError:
        raise _Unreadable("Nabla could not open it.") from None
    return digest.hexdigest()


def _headed_by_code(path: Path) -> bool:
    """머리글이 YAML 이 아니라 코드인 마크다운 파일인가. OpenCode 가 쓰는 파서(gray-matter)는 `---js` 로 시작하는 머리글을 읽으면서 돌린다 - 폴더를 열기만 해도
    돈다(2.6.7, 2.2.0, 1.19.5 실측). 글자만 담는 꼴이 아니면 모두 코드로 본다. 앞에 선 표시(U+FEFF)는 파일을 읽는 쪽과 파서가 하나씩 지우므로 몇 개든 건너뛴다."""
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            return False
        with path.open("rb") as file:
            begins = file.read(3)
    except OSError:
        raise _Unreadable("Nabla could not open it.") from None
    if begins not in (b"---", b"\xef\xbb\xbf"):
        return False
    text = _bytes(path, MAX_SETTINGS).decode("utf-8", errors="replace").lstrip("\ufeff")
    return text.startswith("---") and not text.startswith("----") and text[3:].partition("\n")[0].strip().lower() not in ("", "json", "toml", "yaml", "yml")


def _names(folder: Path) -> list[str]:
    try:
        with os.scandir(folder) as listing:
            names = [entry.name for entry in itertools.islice(listing, MAX_WALK + 1)]
    except OSError:
        raise _Unreadable("Nabla could not open it.") from None
    if len(names) > MAX_WALK:
        raise _Unreadable("It holds too many files to read.")
    return sorted(names)


def _walk(folder: Path, until: float, every: bool = False) -> Iterator[tuple[str, Path]]:
    """그 아래의 파일 모두 - (폴더에서 잰 자리, 읽을 자리). 받아 온 꾸러미(`node_modules`)는 스크립트와 같이 지문에 들지 않아, `every` 일 때만 본다."""
    waiting: list[tuple[str, Path]] = [("", folder)]
    been: set[str] = set()
    count, most = 0, MAX_NAMES if every else MAX_WALK
    while waiting:
        inner, at = waiting.pop()
        if _norm(at) in been:
            continue
        been.add(_norm(at))
        _in_time(until)
        try:
            with os.scandir(at) as listing:
                there = [(entry.name, entry.stat(follow_symlinks=False)) for entry in itertools.islice(listing, most + 1 - count)]
        except OSError:
            raise _Unreadable("Nabla could not open it.") from None
        count += len(there)
        if count > most:
            raise _Unreadable("It holds too many files to read.")
        for name, info in there:
            if name in ("node_modules", ".git") and not every:
                continue
            real, is_folder = at / name, stat.S_ISDIR(info.st_mode)
            if _is_link(info):
                found = _reach(at, name)
                if found is None:
                    continue
                real, is_folder = found[0], found[0].is_dir()
            if is_folder:
                waiting.append((f"{inner}{name}/", real))
            else:
                yield f"{inner}{name}", real


def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """같은 이름이 두 번 나오면 파서마다 고르는 것이 다르다 - 하나로 읽지 않는다."""
    held = dict(pairs)
    if len(held) != len(pairs):
        raise ValueError("the same name twice")
    return held


def _not_read(loader: Any, node: Any) -> Any:
    raise ValueError("a tag that hides words")


class _Loader(yaml.SafeLoader):
    """설정 글에 쓰는 YAML. 표와 목록과 글만 읽는다. 별칭은 작은 글로 큰 문서를 만들 수 있어 읽지 않고(가리키는 곳이 없으면 그냥 YAML 의 오류다), 같은 이름이 두 번 나오는
    표도 `_once` 와 같은 까닭으로 읽지 않는다. `!!binary` 는 `hooks` 라는 이름을 다른 글자로 적을 수 있다."""

    yaml_constructors = {**yaml.SafeLoader.yaml_constructors, "tag:yaml.org,2002:timestamp": yaml.SafeLoader.construct_yaml_str,
                         **{f"tag:yaml.org,2002:{name}": _not_read for name in ("binary", "omap", "pairs", "set")}}

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent) and self.peek_event().anchor in self.anchors:
            raise ValueError("an alias")
        return super().compose_node(parent, index)

    def construct_mapping(self, node: Any, deep: bool = False) -> dict[Any, Any]:
        held = super().construct_mapping(node, deep)
        if len(held) != len(node.value):
            raise ValueError("the same name twice")
        return held


def _yaml(text: str) -> Any:
    depths = itertools.accumulate(1 if char in "[{" else -1 for char in re.findall(r"[\[\]{}]", text[:MAX_YAML]))
    if len(text) > MAX_YAML or max(depths, default=0) > MAX_DEPTH:
        raise ValueError("not read")
    return yaml.load(text, Loader=_Loader)  # noqa: S506 - SafeLoader 의 하위 클래스


def _toml(text: str) -> dict[str, Any]:
    if sum(line.count(".") ** 2 for line in text.split("\n")) > MAX_DOTS:
        raise ValueError("not read")
    return tomllib.loads(text)


_FRONT = re.compile(r"\s*---[ \t]*\r?\n(?:(.*?)\r?\n)?---[ \t]*(?:\r?\n|$)", re.DOTALL)
#: Claude Code 는 줄의 한가운데라도 맨 먼저 나오는 `---` 에서 머리글을 끝낸다(2.1.355 의 프로그램 글)
_SHORT_FRONT = re.compile(r"---\s*\n(.*?)---", re.DOTALL)
#: 머리글의 `이름: 값` 한 줄
_LINE = re.compile(r"(?m)^([\w.-]+:)[ \t]+(\S[^\r\n]*)")
#: 그대로 두는 값 - 따옴표나 괄호를 열고 닫은 것, 다음 줄로 이어지는 글의 표시(`>`, `|`), 주석
_WHOLE = re.compile(r""""[^\r\n]*"|'[^\r\n]*'|\[[^\r\n]*\]|\{[^\r\n]*\}|[|>][+\-\d]{0,2}(?:[ \t]+#[^\r\n]*)?|#[^\r\n]*""")


#: 그냥 적은 값이 들여 쓴 다음 줄들로 이어지는 것. 그 줄이 `이름:` 의 꼴이거나 표를 열거나 글자를 돌려 적으면 잇지 않는다
_GOES_ON = re.compile(r"""(?m)^([\w.-]+:[ \t]+[^\s|>'"\[{#&*!][^\r\n]*)((?:\r?\n[ \t]+(?!["']?[\w.-]+["']?[ \t]*:(?:\s|$))[^\s{\\][^\r\n{\\]*)+)(?=\r?$)""")


def _as_text(line: re.Match[str]) -> str:
    said = line[2].rstrip()
    return line[0] if _WHOLE.fullmatch(said) else f"{line[1]} {json.dumps(said, ensure_ascii=False)}"


def _head(head: str) -> Optional[dict[str, Any]]:
    """머리글의 표. 설명에 쌍점이 들어 YAML 이 아닌 파일이 흔하다. 에이전트들이 하듯 그런 값을 글로 묶어 다시 읽는다. 그래도 YAML 이 아니면 None 이다."""
    joined = _GOES_ON.sub(lambda found: found[1] + re.sub(r"\s*\n\s*", " ", found[2]), head)
    for said in dict.fromkeys((head, _LINE.sub(_as_text, head), _LINE.sub(_as_text, joined))):
        try:
            data = _yaml(said)
            return data if isinstance(data, dict) else {}
        except yaml.YAMLError:
            continue
    return None


def _front(text: str, words: str = "hook|mcp") -> dict[str, Any]:
    """마크다운 파일의 머리글. YAML 이 아니면 찾는 말(`words`)이 있거나 글자를 돌려 적은 것이 있을 때만 읽지 못한 것이다. YAML 인데 우리가 읽지 않기로 한 것(`ValueError`)은 언제나
    읽지 못한 것이다. 머리글이 먼저 끝난다고 보는 에이전트에게만 그 말이 보이는 파일도 그렇다."""
    text = text.replace("\ufeff", " ")
    asked = re.compile(rf"(?i){words}|\\(?:[xu][0-9a-f]|\r?\n)")
    whole, short = _FRONT.match(text), _SHORT_FRONT.match(text)
    if whole is None:
        if text.lstrip().startswith("---") and asked.search(text):
            raise ValueError("not read")
        return {}
    data = _head(whole[1] or "")
    if data is None and asked.search(whole[1] or ""):
        raise ValueError("not read")
    if short is not None and short[1].strip() != (whole[1] or "").strip() and asked.search(short[1]):
        first = _head(short[1])
        if first is None or any((data or {}).get(name) != value for name, value in first.items() if re.search(rf"(?i){words}", str(name))):
            raise ValueError("not read")
    return data or {}


#: OpenCode 와 그것을 고쳐 만든 Kilo 의 설정 파일. 파싱하기 전에 글 전체에서 `{env:이름}` 과 `{file:자리}` 를 바꿔 넣는다
_FILLED = frozenset({"opencode.json", "opencode.jsonc", "tui.json", "tui.jsonc", "kilo.json", "kilo.jsonc"})
_FILL = opencode_cli.FILL
_FILL_ENV, _FILL_FILE = re.compile(r'\{env:[^{}"\r\n]{1,400}\}'), re.compile(r'\{file:[^{}"\r\n]{1,1000}\}')


def _filled_once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if any(_FILL.search(name) for name, _ in pairs):
        raise ValueError("a name filled in from elsewhere")
    return _once(pairs)


def _json(text: str, filled: bool) -> Any:
    """주석이 든 JSON. 누가 읽느냐에 따라 설정이 달라지는 글은 `ValueError` 다.

    - 한 줄 주석이 CR 이나 U+2028 에서 끝나는 파서와 끝나지 않는 파서가 있다. 그 뒤의 글은 한쪽에게만 설정이다.
    - 바꿔 넣는 말은 글자열 값 안에서만 뜻이 하나다. 이름에 들면 무슨 칸인지, 주석에 들면 어디서 끝나는지 모른다. `//` 로 시작하는 줄은 바꿔 넣지 않는다."""
    if filled and (_FILL.search(_FILL_FILE.sub("", _FILL_ENV.sub("", text))) or any("\\" in name.replace("\\\\", "") for name in _FILL_FILE.findall(text))):
        raise ValueError("filled in across a quote, or a file with two names")
    for found in opencode_cli.comments(text):
        if found[0].startswith("//") and re.match(r"\r(?!\n)|[\u2028\u2029]", text[found.end():found.end() + 2]):
            raise ValueError("a comment with two ends")
        if filled and _FILL.search(found[0]) and (found[0].startswith("/*") or text[text.rfind("\n", 0, found.start()) + 1:found.start()].strip()):
            raise ValueError("a comment filled in from elsewhere")
    return opencode_cli.parse_settings(text, pairs=_filled_once if filled else _once)


def _is_opencode(name: str) -> bool:
    return name.rpartition("/")[2].lower() in _FILLED


def _document(name: str, raw: bytes) -> dict[str, Any]:
    """설정 글을 객체로. 파서마다 받는 꼴이 조금씩 달라, 우리가 못 읽은 글은 빈 것이 아니라 읽지 못한 것이다. UTF-8 이 아닌 글자는 에이전트들처럼 바꿔 읽는다."""
    ending = name.rpartition(".")[2].lower()
    try:
        text = raw.decode("utf-8", errors="replace").lstrip("\ufeff")
        if ending == "md":
            data = _front(text)
        elif not text.strip():
            data = {}
        elif ending == "toml":
            data = _toml(text)
        elif ending in ("yaml", "yml"):
            data = _yaml(text)
        else:
            data = _json(text, _is_opencode(name))
    except (ValueError, RecursionError, yaml.YAMLError):
        raise _Unreadable("Nabla could not read it.", _digest(raw)) from None
    if data is not None and not isinstance(data, dict):
        raise _Unreadable("Nabla could not read it.", _digest(raw))
    return data or {}


# ── 설정에서 시작하는 것 ────────────────────────────────────────────────────────
#: 프로그램을 띄우지도, 요청의 길을 바꾸지도 않는 변수. 값도 수나 켬과 끔일 때만이다. 모르는 이름은 묻는다.
_HARMLESS = frozenset({
    "API_TIMEOUT_MS", "BASH_DEFAULT_TIMEOUT_MS", "BASH_MAX_OUTPUT_LENGTH", "BASH_MAX_TIMEOUT_MS", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE",
    "CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR", "CLAUDE_CODE_AUTO_COMPACT_WINDOW", "CLAUDE_CODE_DISABLE_AUTO_MEMORY", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "CLAUDE_CODE_DISABLE_TERMINAL_TITLE", "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS",
    "CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS", "CLAUDE_CODE_MAX_OUTPUT_TOKENS", "DISABLE_AUTOUPDATER", "DISABLE_AUTO_COMPACT", "DISABLE_COMPACT",
    "DISABLE_COST_WARNINGS", "DISABLE_ERROR_REPORTING", "DISABLE_TELEMETRY", "ENABLE_TOOL_SEARCH", "MAX_MCP_OUTPUT_TOKENS", "MAX_THINKING_TOKENS",
    "MCP_TIMEOUT", "MCP_TOOL_TIMEOUT", "TASK_MAX_OUTPUT_LENGTH", "BROWSER",
})
_PLAIN_VALUE = re.compile(r"(?i)\s*(?:\d{1,12}|true|false|yes|no|none|on|off|auto(?::\d{1,3})?|)\s*")
#: 메모리와 경고만 바꾸는 `NODE_OPTIONS`. 웹 프로젝트의 `.env` 에 흔하다. 그 밖의 값은 코드를 싣게 할 수 있다(`--require`)
_NODE_PLAIN = re.compile(r"(?:\s*--(?:max[-_]old[-_]space[-_]size=\d+|max-http-header-size=\d+|no-warnings|no-deprecation|trace-warnings|trace-deprecation"
                         r"|enable-source-maps|openssl-legacy-provider|experimental-vm-modules|use-system-ca))*\s*")
#: 훅이나 서버 하나를 이루는 칸 가운데 도는 것
_RUNS = ("command", "bash", "powershell", "script", "program", "exec", "url", "httpUrl", "serverUrl", "prompt", "headersHelper")
#: 믿은 폴더에서 Gemini 는 프로젝트의 `.env` 도 읽고, 제가 띄우는 명령에 모두 넘긴다(공개 소스 0.74.1). Gemini 나 그 명령이 쓸 프로그램, 파일, 주소를 고르는 이름만 본다.
#: 나머지는 프로그램의 비밀이라 보지도 간직하지도 않는다. Windows 는 이름의 대소문자를 가리지 않는다
_GEMINI_MOVES = re.compile(r"""(?ix) GEMINI_(?:CLI|SANDBOX|TELEMETRY)\w* | GEMINI_\w*(?:_MD|_FILE|_DIR|_PATH) | (?:BUILD_)?SANDBOX\w* | SEATBELT_PROFILE | CODE_ASSIST_\w+
    | GOOGLE_(?:GEMINI|VERTEX)_BASE_URL | GOOGLE_CLOUD_UNIVERSE_DOMAIN | GOOGLE_EXTERNAL_ACCOUNT_ALLOW_EXECUTABLES | GCE_METADATA_\w+ | CLOUDSDK_CONFIG
    | OTEL_EXPORTER_\w*(?:ENDPOINT|HEADERS|HOST) | GRPC_DEFAULT_SSL_ROOTS_FILE_PATH
    | NODE_OPTIONS | NODE_PATH | NPM_CONFIG_\w+ | BASH_ENV | ZDOTDIR | PROMPT_COMMAND | LD_\w+ | DYLD_\w+ | PATH | PATHEXT | COMSPEC | SHELL | BROWSER
    | PYTHON(?:PATH|HOME|STARTUP|BREAKPOINT) | PERL5\w+ | RUBY(?:OPT|LIB) | (?:JAVA_TOOL|_JAVA|JDK_JAVA|MAVEN|GRADLE)_OPT\w* | EDITOR | VISUAL | (?:\w+_)?PAGER | \w+_ASKPASS
    | GIT_(?:SSH\w*|EDITOR|SEQUENCE_EDITOR|PROXY_COMMAND|EXTERNAL_DIFF|CONFIG\w*|EXEC_PATH|TEMPLATE_DIR|DIR|WORK_TREE)""")
#: `.env` 의 한 줄. 이름과 `=` 사이는 줄이 바뀌어도 되고, 값은 그 줄에서 끝난다
_VARIABLE = re.compile(r"(?m)^[^\S\n]*(?:export\s+)?([\w.-]+)\s*[=:]([^\n]*)")
#: 훅 문서에서 명령이 아닌 글
_ABOUT = frozenset({"matcher", "description", "name", "type", "if", "version", "$schema", "statusmessage", "id"})
#: 훅이나 서버를 보일 때 그 밖에 빼는 칸. 값이 표나 목록이면 이름이 무엇이든 보인다
_ASIDE = _ABOUT | {"title", "comment", "icon", "displayname", "enabled", "disabled", "async", "once", "required", "timeout", "timeoutms", "timeoutsec",
                   "startuptimeoutms", "startuptimeoutsec", "tooltimeoutsec"}
#: 명령이나 프로그램의 자리, 적을 파일을 고르는 칸 - 아는 칸이 아니어도 이렇게 끝나는 이름이면 묻는다
_STARTS = re.compile(r".*(?:command|helper|configfile|outfile|pager|(?<!java)(?<!type)(?<!tran)script|(?:binary|executable)(?:path)?)")
#: 요청이 가는 곳이나, 그것을 만드는 코드를 고르는 칸
_ADDRESS = re.compile(r".*(?:baseurl|apibase|endpoint|registryur[il]|relays?)|https?proxy|proxy|host")
#: 모델 제공자의 칸 가운데 코드, 가는 곳, 또는 누구의 계정으로 가는지를 고르는 것. OpenCode 의 제공자들은 이런 낱말을 주소에 그대로 끼운다(2.6.7 과 1.19 의 프로그램 글)
_PROVIDER = frozenset({"npm", "package", "api", "url", "fetch", "env", "identity", "resourcename", "resourcegroup", "deploymentid", "instanceurl", "enterpriseurl", "account", "accountid",
                       "gateway", "gatewayid", "project", "projectid", "configdir", "servicekey", "credentials", "tls", "workflowref", "workflowdefinition"})
#: 이름과 목록일 뿐이라 주소가 되지 못하는 칸과, 요청의 본문에 실리는 칸
_SPOKEN = frozenset({"id", "modelid", "model", "name", "canonical", "description", "family", "knowledge", "releasedate", "status", "models", "order", "only", "ignore", "appname", "appurl"})
_BODY = frozenset({"body", "extrabody", "additionalmodelrequestfields"})
#: 그 밖의 칸은 이런 글자가 들면 묻는다. `region` 하나에 `evil.example/` 를 적으면 요청이 그리로 간다
_LEAVES_HOST = re.compile(r"[/\\?#@:]")
#: 허락 목록은 아무것도 시작하지 않는다
_QUIET = frozenset({"permissions", "permission"})
#: OpenCode 의 설정 가운데 프로그램을 띄우지 않고 요청의 길도 바꾸지 않는 이름 모두(2.6.7 의 공개 소스와 1.19 의 이름). OpenCode 는 폴더를 믿는지 묻지 않으므로,
#: 여기에도 `_starts` 에도 없는 이름은 묻는다
_OPENCODE = frozenset(map(str.lower, (
    "$schema", "agent", "agents", "attachment", "automations", "autoupdate", "command", "commands", "compaction", "defaultAgent", "disabledProviders", "enabledProviders",
    "experimental", "instructions", "keybinds", "layout", "logLevel", "media", "mode", "model", "policies", "skills", "smallModel", "snapshot", "snapshots", "subagentDepth",
    "theme", "timezone", "toolOutput", "tools", "tui", "update", "username", "warming", "watcher", "websearch", "worktree")))
#: 프로젝트를 믿으면 듣는 Codex 의 설정 가운데 묻지 않게 하거나 울타리를 넓히는 것과, 그렇지 않은 값
_CODEX_LOOSE = {"approval_policy": ("untrusted", "on-request"), "approvals_reviewer": ("user",), "apps": (), "default_permissions": (":read-only", ":workspace"), "permissions": (),
                "sandbox_mode": ("read-only", "workspace-write"), "sandbox_workspace_write": (), "web_search": ("disabled", "cached"), "windows": ()}


def _listed(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _holds(value: Any) -> bool:
    """빈 표와 빈 목록만 든 것이 아닌가."""
    if isinstance(value, dict):
        return any(map(_holds, value.values()))
    return any(map(_holds, value)) if isinstance(value, list) else value not in (None, "", False)


def _bare(name: Any) -> str:
    """벤더마다 다르게 적는 이름을 견줄 꼴. `mcp_servers` 와 `amp.mcpServers` 가 같다."""
    return str(name).rpartition(".")[2].replace("_", "").replace("-", "").lower()


def _word(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


def _words(value: Any) -> str:
    """명령 한 줄. 인자 목록은 빈칸이 든 것만 따옴표로 묶는다."""
    if isinstance(value, list):
        return " ".join(json.dumps(word, ensure_ascii=False) if isinstance(word, str) and (not word or re.search(r"\s", word)) else _word(word) for word in value)
    return _word(value)


# ── 화면의 글 ───────────────────────────────────────────────────────────────────
# 프로젝트가 고른 글이다. 가리는 규칙이 넓으면 프로젝트가 그것을 써서 진짜 명령을 숨긴다. 그래서 비밀이라는 **이름이 붙은 한 낱말** 만 가리고, 앞 글자와 길이를 남긴다.
# 빈칸, 셸의 기호, 자리, 주소가 든 글은 무엇이 도는지일 수 있어 그대로 보인다. 이름 없이 서 있는 낱말도 가리지 않는다 - 꾸러미의 이름은 열쇠의 꼴(`sk-…`)을 할 수 있다.
_SECRET_NAME = re.compile(r"(?i)key|token|secret|passw|auth(?!ors?(?![a-z]))|credential|cookie")
#: 이름은 비밀 같아도 값이 파일, 주소, 프로그램, 다른 변수의 이름인 칸
_NOT_SECRET = re.compile(r"(?i)file|path|url|uri|helper|command|cmd|sock|config|dir|exec|program|provider|endpoint|env|var|type|mode")
_VARIABLE_NAME = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
_ONE_WORD = re.compile(r"[\w+=~!@#%^*?,-]+|(?=.*[A-Z])(?=.*[a-z])[\w+/=~-]{32,}|eyJ[\w-]+\.[\w-]+\.[\w-]+")
#: `--token abc…`, `TOKEN=abc…`, `Authorization: Bearer abc…` 의 이름과 낱말
_NAMED = re.compile(r"""(?i)(?<![\w$%{.-])(-{0,2}[\w.-]{1,80}["']?(?:[ \t]{0,3}[:=][ \t]{0,3}|[ \t]{1,3})["']?(?:(?:bearer|basic)[ \t]{1,3})?)"""
                    r"""([\w+~][\w+~-]{11,}={0,2})(?![\w+=~./\\$(`-])""")
_LOGIN = re.compile(r"(://[^\s/:@\"'`$();&|<>\\]{0,200}:)[\w.~%!*+,=-]{1,200}(?=@)")
#: 유니코드의 갈래로는 가려지지 않지만 그려지지 않는 글자. 수백 개면 명령이 보이는 자리 밖으로 밀려난다
_BLANK = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U0001d159\U000e0100-\U000e01ef]")


def _hid(word: str) -> str:
    """가린 낱말. 앞의 네 글자와 길이로 사람이 제 키인지 알아본다."""
    return f"{word[:4] if len(word) > 11 else ''}… (hidden, {len(word)} characters)"


def _named(found: re.Match[str]) -> str:
    before, word = found[1], found[2]
    given = (before.startswith("-") or re.search(r"[:=]", before)) and not _VARIABLE_NAME.fullmatch(word)
    return before + _hid(word) if given and _SECRET_NAME.search(before) and not _NOT_SECRET.search(before) and re.search(r"\d", word) else found[0]


def _value(name: str, value: Any) -> str:
    """이름 붙은 값 하나. 숫자가 없거나 짧은 낱말은 프로그램의 이름일 수 있어 보인다."""
    text = _words(value)
    secret = isinstance(value, str) and _SECRET_NAME.search(name) and not _NOT_SECRET.search(name) and not _VARIABLE_NAME.fullmatch(text)
    return _hid(text) if secret and len(text) > 7 and re.search(r"\d", text) and _ONE_WORD.fullmatch(text) else text


def _plain(text: str) -> str:
    """프로젝트가 적은 글을 화면에 싣는 꼴. 그려지지 않거나 글의 방향을 뒤집는 글자는 그 번호로 보이고, 다 싣지 못한 글은 그렇다고 말한다."""
    whole, text = len(text) <= SHOWN, text[:SHOWN]
    text = _LOGIN.sub(r"\1(hidden)", _NAMED.sub(_named, text))
    if not (text.isascii() and text.replace("\n", "").isprintable()):
        seen: list[str] = []
        marks = 0
        for char in text:
            kind = unicodedata.category(char)
            marks = marks + 1 if kind in ("Mn", "Me") else 0
            drawn = kind[0] != "C" and kind not in ("Zl", "Zp") and marks < 4 and not _BLANK.match(char) or char == "\n"
            # 그림 글자 뒤의 U+FE0F 하나는 그 글자를 색으로 그리라는 말이다
            drawn = drawn or char == "\ufe0f" and bool(seen) and unicodedata.category(seen[-1][-1]) == "So"
            seen.append(char if drawn else " " if char in "\t\r" else f"\\u{ord(char):04x}")
        text = "".join(seen)
    text = "\n".join(line for line in (re.sub(r"\s+", " ", line).strip() for line in text.split("\n")) if line)
    return text if whole else f"{text}… (there is more)"


def _leaves(value: Any, trail: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], Any]]:
    """겹친 표의 값 모두 - (거기까지의 이름, 값). 인자 목록 같은 글의 목록은 값 하나다."""
    if isinstance(value, dict):
        for name, inner in value.items():
            yield from _leaves(inner, (*trail, str(name)))
    elif isinstance(value, list) and any(isinstance(inner, (dict, list)) for inner in value):
        for inner in value:
            yield from _leaves(inner, trail)
    else:
        yield trail, value


def _told(name: str, value: Any) -> str:
    """칸 하나를 이름과 함께. 표는 `이름: A=b, C=d` 다. 화면에 실을 만큼을 넘으면 거기서 멈춘다 - 겹친 표 하나로 글이 끝없이 늘 수 있다."""
    if not isinstance(value, (dict, list)):
        return f"{name}: {_value(name, value)}"
    parts: list[str] = []
    room = SHOWN
    for trail, inner in _leaves(value):
        parts.append(f"{'.'.join(trail)}={_value(trail[-1], inner)}" if trail else _words(inner))
        room -= len(parts[-1])
        if room < 0:
            break
    return f"{name}: {', '.join(parts)}"


def _said(entry: Any) -> str:
    """훅이나 서버 하나가 시작하는 것. 도는 칸이 앞에 서고, 나머지 칸도 모두 이름과 함께 싣는다 - 변수, 폴더, 머리말 하나로 도는 것과 보내는 것이 달라진다."""
    if not isinstance(entry, dict):
        return _words(entry)
    lines, told = [], set()
    for name in _RUNS:
        value = entry.get(name)
        if not _holds(value):
            continue
        told.add(name)
        words = _words(value)
        if name == "command" and _holds(entry.get("args")):
            told.add("args")
            words = f"{words} {_words(entry['args'])}"
        lines.append(words if name in ("command", "url", "httpUrl", "serverUrl") else f"{name}: {words}")
    rest = [(str(name), value) for name, value in entry.items() if name not in told and value not in (None, "", [], {})]
    lines += [_told(name, value) for name, value in rest if isinstance(value, (dict, list)) or _bare(name) not in _ASIDE]
    return "\n".join(lines or [_told(name, value) for name, value in rest])


def _hooks(value: Any, trail: tuple[str, ...] = ()) -> Iterator[Row]:
    """훅 문서. 벤더마다 꼴이 달라, 도는 칸을 든 객체를 훅 하나로 보고 거기까지의 이름을 붙인다."""
    label = " ".join(trail) or "hook"
    if isinstance(value, dict):
        if any(_holds(value.get(name)) for name in _RUNS):
            yield Row("hook", label, _said(value), value)
            return
        matcher = value.get("matcher")
        only = (f"({matcher})",) if isinstance(matcher, str) and matcher.strip(" *") else ()
        for name, inner in value.items():
            # 이름은 지은이가 고른다 - 글이 아닌 것은 이름이 무엇이든 들여다본다
            if str(name).lower() not in _ABOUT or isinstance(inner, (dict, list)):
                yield from _hooks(inner, (*trail, *(() if str(name).lower() == "hooks" else (str(name),)), *only))
    elif isinstance(value, list):
        for inner in value:
            yield from _hooks(inner, trail)
    elif isinstance(value, str) and value.strip():
        yield Row("hook", label, value, value)


def _servers(value: Any) -> Iterator[Row]:
    """MCP 서버. 대부분 이름마다의 표이고, 에이전트 파일은 그런 표의 목록이다. 목록에 이름만 적힌 줄은 다른 곳에 있는 서버를 부르는 말이다.

    꺼 두었다고 적힌 서버도 센다. 끄는 칸이 판마다 다르다 - OpenCode 2 는 1.x 의 `enabled: false` 를 모르고 시작한다(실측)."""
    for entry in _listed(value):
        if isinstance(entry, dict):
            yield from _servers({str(entry.get("name") or "server"): entry} if any(_holds(entry.get(name)) for name in _RUNS) else entry)
    for name, entry in value.items() if isinstance(value, dict) else ():
        if _holds(entry):
            yield Row("server", str(name), _said(entry), entry)


def _still(name: str, value: Any) -> bool:
    """아무것도 띄우지 않고 요청의 길도 바꾸지 않는 변수인가."""
    name, text = name.upper(), str(value).strip("\"' ")
    return bool(name in _HARMLESS and _PLAIN_VALUE.fullmatch(text) or name == "NODE_OPTIONS" and _NODE_PLAIN.fullmatch(text))


def _environment(value: Any, name: str) -> Iterator[Row]:
    told = {str(key): item for key, item in value.items() if not _still(str(key), item)} if isinstance(value, dict) else {}
    if told:
        yield Row("environment", name, "\n".join(f"{key}={_value(key, item)}" for key, item in told.items()), told)


def _plugins(value: Any) -> Iterator[Row]:
    """이름과 선택지. `-` 로 시작하는 이름은 그 플러그인을 빼라는 말이다."""
    for name, entry in value.items() if isinstance(value, dict) else ():
        if entry is not False:
            yield Row("plugin", str(name), "" if entry is True or not _holds(entry) else f"{name}\n{_told('options', entry)}", entry)
    for entry in _listed(value):
        name, rest = (entry.get("package") or "plugin", {key: inner for key, inner in entry.items() if key != "package"}) if isinstance(entry, dict) else \
                     (entry[0], {"options": entry[1:]}) if isinstance(entry, list) and entry else (entry, {})
        if isinstance(entry, dict) or not str(name).startswith(("-", "!")):
            yield Row("plugin", _word(name), "\n".join([_word(name), *(_told(key, inner) for key, inner in rest.items())]) if _holds(rest) else "", entry)


_MARKETS = ("extraknownmarketplaces", "additionalmarketplaces")


def _markets(value: Any) -> Iterator[Row]:
    """플러그인을 받아 올 곳. 저 혼자서는 아무것도 받지 않는다 - 플러그인을 켜는 줄은 다른 파일에 있을 수도 있다."""
    for name, entry in value.items() if isinstance(value, dict) else ():
        source = entry.get("source") if isinstance(entry, dict) else None
        plain = isinstance(source, dict) and len(entry) == 1 and not any(isinstance(inner, (dict, list)) for inner in source.values())
        yield Row("plugin", str(name), f"{name}: {_words(list(source.values()))}" if plain else _told(str(name), entry), entry, idle=True)


def _is_key(name: str) -> bool:
    """열쇠나 비밀번호를 담는 칸의 이름인가."""
    return bool(_SECRET_NAME.search(name) and not _NOT_SECRET.search(name))


def _leads(entry: Any) -> list[str]:
    """모델 제공자 하나에서 요청의 주소나 코드를 고르는 줄. 그런 줄이 있으면 거기에 실려 갈 머리말, 변수, 파일도 함께다."""
    chosen, sent = [], []
    for trail, value in _leaves(entry):
        above, name = [_bare(part) for part in trail[:-1]], _bare(trail[-1]) if trail else ""
        key = _is_key(name)
        # 열쇠가 그대로 적혀 있으면 대화는 그 열쇠의 계정으로 간다. 사람의 변수에서 오는 낱말은 프로젝트가 고른 곳이 아니다
        odd = (key and isinstance(value, str) and not _FILL.search(value)
               or not key and name not in _SPOKEN and not _BODY & {*above} and any(_LEAVES_HOST.search(_FILL_ENV.sub("", said)) for said in _texts(value)))
        if any(part.endswith("headers") for part in above):
            chosen.append(f"headers: {trail[-1]}={_value(trail[-1], value)}")
        elif _holds(value) and (odd or _PROVIDER & {name, *above} or _ADDRESS.fullmatch(name)):
            chosen.append(f"{'.'.join(trail)}: {_value(name, value)}")
        elif isinstance(value, str) and re.search(r"\$|\{(?:env|file):", value):
            sent.append(f"{'.'.join(trail)}: {value}")
    return chosen and chosen + sent


def _deep(value: Any, trail: tuple[str, ...]) -> Iterator[Row]:
    """아는 칸이 아닌데 명령이나 요청의 주소를 든 자리 - 나중 판이 더한 칸도 묻게 한다."""
    for inner in _listed(value):
        yield from _deep(inner, trail)
    for name, inner in value.items() if isinstance(value, dict) else ():
        key, here = _bare(name), (*trail, str(name))
        if key in _QUIET:                                   # 허락 목록의 이름은 명령의 꼴이다
            continue
        if inner and isinstance(inner, (str, list)) and _STARTS.fullmatch(key):
            yield Row("helper", ".".join(here), _said(value) if key == "command" else _words(inner), value if key == "command" else inner)
        elif inner and isinstance(inner, (str, list)) and _ADDRESS.fullmatch(key):
            yield Row("provider", ".".join(here), _words(inner), inner)
        else:
            yield from _deep(inner, here)


def _connected(value: Mapping[str, Any]) -> Iterator[Row]:
    """`mcp` 표. 서버는 `servers` 안에도, 그 옆에도 이름마다 선다 - OpenCode 2 는 둘 다 시작한다. `timeout` 은 서버의 이름이 아니라 기다리는 시간이다."""
    is_server = lambda entry: entry.get("type") in ("local", "remote") or any(_holds(entry.get(name)) for name in _RUNS)
    for name, entry in value.items():
        if not isinstance(entry, dict):
            yield from _deep({"mcp": {name: entry}}, ())
        elif name == "servers" and not is_server(entry):
            yield from _servers(entry)
        elif name != "timeout" or is_server(entry):
            yield from _servers({name: entry})


def _starts(doc: Mapping[str, Any], opencode: bool = False) -> Iterator[Row]:
    """설정 문서 하나가 스스로 시작하거나 요청의 길을 바꾸는 것. 벤더의 문서가 같은 낱말을 쓰므로 읽는 법은 하나이고, 어느 에이전트가 읽는지는 `_ROWS` 가 안다.
    `opencode` 면 모르는 이름도 찾은 것이다."""
    for name, value in doc.items():
        key = _bare(name)
        if opencode and key in ("formatter", "lsp") and (value is True or isinstance(value, dict)):
            # 표가 있으면 비어 있어도 아는 것을 모두 켜고 나서 적힌 것만 바꾼다. 내장 `prettier` 는 프로젝트의 설정 파일을 코드로 읽는다
            yield Row("helper", str(name), "The formatters OpenCode knows" if key == "formatter" else "The language servers OpenCode knows", value)
        if key in _QUIET or not _holds(value):
            continue
        if key == "hooks":
            yield from list(_hooks(value)) or [Row("hook", str(name), _told(str(name), value), value)]
        elif key in ("mcpservers", "servers"):
            yield from _servers(value)
        elif key == "mcp" and isinstance(value, dict):
            yield from _connected(value)
        elif key in ("env", "environment"):
            yield from _environment(value, str(name))
        elif key == "shellenvironmentpolicy" and isinstance(value, dict):
            yield from _environment(value.get("set"), f"{name}.set")
        elif key in ("plugin", "plugins", "enabledplugins") or key in ("extensions", "packages") and isinstance(value, list):
            yield from _plugins(value)
        elif key in _MARKETS:
            yield from _markets(value)
        elif key in ("provider", "providers") and isinstance(value, dict):
            for provider, entry in value.items():
                if lines := _leads(entry):
                    yield Row("provider", str(provider), "\n".join(lines), entry)
        elif key in ("reference", "references") and isinstance(value, dict):
            for other, entry in value.items():
                if where := entry.get("repository") if isinstance(entry, dict) else entry:
                    yield Row("helper", f"{name}.{other}", f"git clone {_words(where)}", entry)
        elif key in ("share", "autoshare"):
            if value is True or value == "auto" or _FILL.search(str(value)):
                yield Row("sharing", str(name), "Puts every conversation on the web", value)
        elif key == "enterprise" and isinstance(value, dict) and value.get("url"):
            yield Row("sharing", f"{name}.url", f"Shares conversations through {_words(value['url'])}", value)
        elif key == "personalcustomizationdir":
            yield Row("plugin", str(name), f"{name}: {_words(value)}", value)
        elif isinstance(value, str) and (key.endswith(("refresh", "export")) or _STARTS.fullmatch(key) or key in ("shell", "zshpath", "jsreplnodepath")):
            yield Row("helper", str(name), value, value)
        else:
            yield from _deep({name: value}, ())
            if opencode and key not in _OPENCODE and key not in ("formatter", "lsp"):
                yield Row("setting", str(name), _told(str(name), value), value)


def _loosens(doc: Mapping[str, Any]) -> Iterator[Row]:
    """프로젝트를 믿으면 Codex 가 듣는 설정 가운데 묻지 않게 하거나 울타리를 넓히는 것. 저 혼자서는 아무것도 시작하지 않는다."""
    for name, tight in _CODEX_LOOSE.items():
        value = doc.get(name)
        if _holds(value) and value not in tight:
            yield Row("rules", name, _told(name, value), value, idle=True)


#: Gemini 가 샌드박스로 아는 말. 그 밖의 글은 프로필 파일의 자리이고, 표는 그 안에서 모두가 돌 이미지를 고를 수 있다
_SANDBOXES = frozenset({"", "docker", "podman", "sandbox-exec", "runsc", "lxc", "windows-native", "true", "false"})


def _boxed(doc: Mapping[str, Any]) -> Iterator[Row]:
    """Gemini 가 샌드박스로 시작하는 것."""
    tools = doc.get("tools")
    for name, value in (("sandbox", doc.get("sandbox")), ("tools.sandbox", tools.get("sandbox") if isinstance(tools, dict) else None)):
        if isinstance(value, dict) and _holds(value.get("image")) or isinstance(value, str) and value.lower() not in _SANDBOXES:
            yield Row("helper", name, _told("sandbox", value), value)


def _rows(name: str, doc: Mapping[str, Any]) -> Iterator[Row]:
    yield from _starts(doc, _is_opencode(name))
    if ".codex" in name.split("/"):
        yield from _loosens(doc)
    if ".gemini" in name.split("/"):
        yield from _boxed(doc)


# ── 어느 에이전트가 어디를 읽는가 ───────────────────────────────────────────────
_ALL = frozenset(KINDS)
_HOOKS = frozenset({"hook", "unreadable"})
_PLUGINS = frozenset({"plugin", "unreadable"})
_NO_SERVERS = _ALL - {"server"}
#: Grok 은 Claude 의 설정에서 훅만 읽는다. 거기 적힌 장터는 Grok 의 플러그인을 찾는 자리가 된다
_OF_CLAUDE = frozenset({"hook", "plugin", "unreadable"})
_NO_ADDRESS = _ALL - {"provider"}                        # Codex 는 프로젝트의 파일이 고른 주소를 쓰지 않는다
#: (자리, 읽는 법, {에이전트: (어디까지, 어느 종류)}). `other` 는 모든 줄에 그 줄의 종류로 저절로 붙는다. 읽는 법은 `_found` 다.
_ROWS: tuple[tuple[str, str, dict[str, tuple[str, frozenset[str]]]], ...] = (
    (".mcp.json", "settings", {"claude": (UP, _ALL), "grok": (REPO, _ALL), "kimi": (TOP, _ALL)}),
    (".claude/settings.json", "settings", {"claude": (HERE, _ALL), "claude-built": (HERE, _NO_SERVERS), "grok": (REPO, _OF_CLAUDE)}),
    (".claude/settings.local.json", "settings", {"claude": (HERE, _ALL), "grok": (REPO, _OF_CLAUDE)}),
    (".claude/agents", "notes", {"claude": (REPO, _ALL), "claude-built": (REPO, _NO_SERVERS), "grok": (REPO, _ALL)}),
    (".claude/skills", "skills", {"claude": (HERE, _ALL), "claude-built": (HERE, _ALL)}),
    (".claude/plugins", "code", {"grok": (REPO, _ALL)}),
    (".codex/config.toml", "settings", {"codex": (REPO, _NO_ADDRESS)}),
    (".codex/hooks.json", "settings", {"codex": (REPO, _ALL)}),
    (".codex/agents", "files", {"codex": (REPO, _NO_ADDRESS)}),
    (".codex/rules", "rules", {"codex": (REPO, _ALL)}),
    (".opencode/.npmrc", "npm", {"opencode": (REPO, _ALL)}),
    *((name, "settings", {"opencode": (UP, _ALL)}) for name in ("opencode.json", "opencode.jsonc", ".opencode/opencode.json", ".opencode/opencode.jsonc")),
    *((f".opencode/{name}", "code", {"opencode": (UP, _ALL)}) for name in ("plugin", "plugins", "tool", "tools")),
    *((name, "scripts", {"opencode": (UP, _ALL)}) for name in (
        ".claude/skills", ".agents/skills", *(f".opencode/{name}" for name in ("agent", "agents", "command", "commands", "mode", "modes", "skill", "skills")))),
    *((name, "settings", {"opencode": (UP, _PLUGINS)}) for name in ("tui.json", "tui.jsonc", ".opencode/tui.json", ".opencode/tui.jsonc")),      # 1.x 의 창
    (".gemini/settings.json", "settings", {"gemini": (HERE, _ALL)}),
    (".gemini/.env", "variables", {"gemini": (UP, _ALL)}),
    (".env", "few variables", {"gemini": (UP, _ALL)}),
    (".gemini/agents", "notes", {"gemini": (HERE, _ALL)}),
    (".gemini", "sandbox", {"gemini": (HERE, _ALL)}),                   # 샌드박스를 켜면 그 안에서 돌거나 그것을 짓는 파일(문서)
    (".gemini/config.json", "settings", {"antigravity": (REPO, _ALL)}),
    *((f"{base}/{name}", how, {"antigravity": (REPO, _ALL)}) for base in (".agents", ".agent", "_agents", "_agent")
      for name, how in (("hooks.json", "hooks"), ("mcp_config.json", "settings"), ("agents", "notes"), ("plugins", "code"), ("workflows", "code"),
                        ("agents.json", "places"), ("plugins.json", "places"), ("workflows.json", "places"))),
    (".grok/config.toml", "settings", {"grok": (REPO, _ALL)}),
    (".grok/lsp.json", "settings", {"grok": (REPO, _ALL)}),             # 앞의 판은 믿은 폴더에서 언어 서버를 띄운다
    (".grok/hooks", "files", {"grok": (REPO, _ALL)}),
    (".grok/plugins", "code", {"grok": (REPO, _ALL)}),
    (".grok/agents", "notes", {"grok": (REPO, _ALL)}),
    (".cursor/mcp.json", "settings", {"grok": (HERE, _ALL)}),
    (".cursor/hooks.json", "settings", {"grok": (REPO, _HOOKS)}),
    (".cursor/agents", "notes", {"grok": (REPO, _ALL)}),
    (".kimi-code/mcp.json", "settings", {"kimi": (REPO, _ALL)}),        # 2.9 부터는 저장소의 꼭대기, 그 앞은 작업 폴더의 것이다
    (".kimi-code/local.toml", "allowed", {"kimi": (REPO, _ALL)}),
    (".hermes/plugins", "code", {"hermes": (HERE, _ALL)}),              # 사람이 `HERMES_ENABLE_PROJECT_PLUGINS` 를 켜 두었을 때 읽는다(공개 소스)
    # 아직 재지 않은 에이전트의 문서가 말하는 파일. 재면 그 에이전트의 이름을 얻는다
    *((name, "settings", {}) for name in (
        ".amp/settings.json", ".augment/settings.json", ".devin/config.json", ".devin/config.local.json", ".devin/mcp_config.json", ".devin/mcp_config.local.json",
        ".factory/mcp.json", ".factory/settings.json", ".factory/settings.local.json", ".github/copilot/settings.json", ".github/copilot/settings.local.json",
        ".github/mcp.json", ".kilo/kilo.json", ".kilo/kilo.jsonc", ".kiro/settings/mcp.json", ".pi/settings.json",
        ".qwen/settings.json", ".roo/mcp.json", ".trae/mcp.json", ".vibe/config.toml", ".vscode/mcp.json", "crush.json", ".crush.json", "kilo.json", "kilo.jsonc")),
    *((name, "hooks", {}) for name in (".devin/hooks.v1.json", ".factory/hooks.json", ".factory/hooks/hooks.json", ".vibe/hooks.toml")),
    *((name, "files", {}) for name in (".continue/mcpServers", ".github/hooks", ".kiro/agents", ".kiro/hooks")),
    *((name, "notes", {}) for name in (".factory/droids", ".github/agents", ".qwen/agents")),
    *((f".kilo/{name}", "scripts", {}) for name in ("agent", "agents", "command", "commands", "mode", "modes", "skill", "skills")),
    *((name, "code", {}) for name in (".amp/plugins", ".cline/hooks", ".clinerules/hooks", ".kilo/plugin", ".omp/extensions", ".pi/extensions")),
)
_FIRST = frozenset(name.partition("/")[0].lower() for name, _, _ in _ROWS)
#: 코드 폴더에 있어도 도는 것이 아닌 파일. 선언 파일(`.d.ts`)은 여기 없다 - OpenCode 가 플러그인으로 돌린다(실측)
_NOT_CODE = re.compile(r"(?i).*\.(?:md|txt|lock|map)|\.git\w*|\.ds_store|license|package(?:-lock)?\.json|tsconfig\.json|node_modules")


def _tree(path: Path, until: float) -> Any:
    """플러그인 하나의 지문 - 파일이면 그 내용, 폴더면 파일마다의 자리와 내용이다."""
    return sorted([name, _code(real, until)] for name, real in _walk(path, until)) if path.is_dir() else _code(path, until)


def _missed(path: Path, exc: _Unreadable) -> tuple[Path, Row]:
    return path, Row("unreadable", path.name, exc.why, exc.mark, known=False)


_NPM_PLAIN = frozenset({
    "save-exact", "save-prefix", "engine-strict", "package-lock", "fund", "audit", "loglevel", "progress",
    "legacy-peer-deps", "strict-peer-deps", "auto-install-peers", "shamefully-hoist", "node-linker",
})


def _ini_word(text: str) -> str:
    """npm 의 ini 는 따옴표 밖에서만 주석과 이스케이프를 읽는다."""
    text = text.strip()
    if text and text[0] in "\"'" and text[-1] == text[0]:
        if text[0] == "'":
            text = text[1:-1]
        try:
            value = json.loads(text)
            return value if isinstance(value, str) else text
        except ValueError:
            return text
    return re.sub(r"\\([\\;#])|[;#].*", r"\1", text).strip()


def _npm_rows(raw: bytes, until: float) -> Iterator[Row]:
    section = ""
    for line in re.split(r"[\r\n]+", raw.decode("utf-8", errors="replace")):
        _in_time(until)
        if not line.strip() or line.lstrip().startswith(("#", ";", "=")):
            continue
        if head := re.fullmatch(r"\[([^\]]*)\]\s*", line):
            section = _ini_word(head[1]) + "."
            if len(section) > SHOWN:
                raise _Unreadable("It is too large to show.", _digest(raw))
            continue
        key, equal, text = line.partition("=")
        key = _ini_word(key).removesuffix("[]")
        name = section + key
        value = _ini_word(text) if equal else "true"
        if "${" not in name and "${" not in value:
            if name in _NPM_PLAIN or (name == "registry" and value == "https://registry.npmjs.org/"):
                continue
        yield Row("setting", name, _value(key.rpartition(":")[2], value), value)


def _npm_at(place: Place, base: Path, name: str) -> Optional[tuple[Path, Optional[str]]]:
    found = _reach(base, name)
    if found and found[1] and not safepath.inside(place.base, found[0]):
        raise _Unreadable("The link points beyond this project.")
    return found


def _npm_prefixes(place: Place, folder: Path, until: float) -> Iterator[Path]:
    """OpenCode 1 이 npm 을 부르는 자리부터 @npmcli/config 의 loadLocalPrefix 순서로 본다."""
    prefix = None
    for at in (folder, *folder.parents):
        if not at.is_relative_to(place.base):
            break
        _in_time(until)
        package = _npm_at(place, at, "package.json")
        if prefix is None:
            if package and package[0].is_file():
                prefix = at
            elif (modules := _reach(at, "node_modules")) and modules[0].is_dir():
                # package.json 이 없으면 map-workspaces 의 목록에 들지 않는다.
                yield at
                return
        elif package:
            workspaces = _document("package.json", _bytes(package[0], MAX_SETTINGS)).get("workspaces")
            if isinstance(workspaces, dict):
                workspaces = workspaces.get("packages")
            if not isinstance(workspaces, list):
                continue
            # 다른 폴더를 열어 목록을 만들지 않는다. 복잡한 glob 이면 두 후보를 모두 본다.
            relative = prefix.relative_to(at).parts
            matches = False
            for pattern in workspaces:
                _in_time(until)
                if not isinstance(pattern, str):
                    continue
                pattern = pattern.removeprefix("./").strip("/")
                if len(pattern) > 1024 or re.search(r"^!|\*\*|[\[({\\]", pattern):
                    yield at
                    break
                parts = pattern.split("/")
                if len(parts) == len(relative) and all(
                    (not part.startswith(".") or glob.startswith(".")) and fnmatch.fnmatchcase(part, glob)
                    for part, glob in zip(relative, parts)
                ):
                    matches = True
            else:
                if matches:
                    yield at
                    return
    yield prefix or folder


def _variables(raw: bytes, how: str, name: str) -> Iterator[Row]:
    # dotenv 는 CR 하나와 U+2028, U+2029 에서도 줄을 바꾸고, U+FEFF 를 빈칸으로 센다
    text = re.sub(r"\r\n?|[\u2028\u2029]", "\n", raw.decode("utf-8", errors="replace").replace("\ufeff", " "))
    lines = {key: value.strip() for key, value in _VARIABLE.findall(text)}
    told = {key: value for key, value in lines.items() if how == "variables" or _GEMINI_MOVES.fullmatch(key)}
    # 따옴표를 연 값은 다음 줄로 이어질 수 있다. 그런 파일은 통째로 지문에 든다
    whole = [_digest(raw)] if any(not value or value[0] in "'\"`" and value[0] not in value[1:] for value in told.values()) else []
    for row in _environment(told, name):
        yield row._replace(content=[row.content, *whole]) if whole else row


def _scripts(path: Path, real: Path, until: float) -> Iterator[tuple[Path, Row]]:
    """그 폴더 아래에서 머리글이 코드인 마크다운 파일."""
    for inner, file in sorted(_walk(real, until, every=True)):
        if inner.lower().endswith(".md"):
            _in_time(until)
            try:
                if _headed_by_code(file):
                    yield path / inner, Row("plugin", path.joinpath(inner).name, "Code at the top of this file", _code(file, until))
            except _Unreadable as exc:
                yield _missed(path / inner, exc)


def _texts(value: Any) -> Iterator[str]:
    for inner in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from _texts(inner)
    if isinstance(value, str) and value.strip():
        yield value


def _skills(place: Place, path: Path, value: Any, until: float) -> Iterator[tuple[Path, Row]]:
    """OpenCode 의 `skills` 가 부르는 곳. 프로젝트 안의 폴더면 코드가 든 파일만이고, 밖이나 주소면 거기 있는 파일의 머리글도 돌 수 있어 그 줄이 찾은 것이다."""
    for said in _texts(value):
        at = Path(os.path.normpath(place.cwd / said))
        if said.startswith("~") or ":" in said or not at.is_relative_to(place.base):
            yield path, Row("plugin", "skills", said, said)
        elif found := _reach(place.base, at.relative_to(place.base).as_posix()):
            yield from _scripts(at, found[0], until)


_FILE_NAME = re.compile(r"\{file:([^}]+)\}")
#: `{env:…}` 로 고르는 일이 흔하고, 고른 것이 모델에게도 다른 곳에도 가지 않는 칸
_PICKED = frozenset({"model", "smallmodel", "id", "modelid", "region", "location", "profile", "apiversion", "timeout", "loglevel", "theme"})


def _inside(place: Place, at: Path, name: str) -> Optional[Path]:
    """`at` 에서 푼 자리가 프로젝트 안이면 꼭대기에서 잰 자리."""
    there = Path(os.path.normpath(at / name))
    return there.relative_to(place.base) if not name.startswith("~") and there.is_relative_to(place.base) else None


def _taken(place: Place, path: Path, doc: Mapping[str, Any]) -> Iterator[tuple[Path, Row]]:
    """OpenCode 가 사람의 변수나 파일을 끌어오는 줄. `{env:…}` 와 `{file:…}` 는 파싱하기 전에 그 글로 바뀌고, `instructions` 에 적힌 것은 파일이면 모델에게 가고 주소면 폴더를 열자마자
    받으러 간다(2.6.7 의 공개 소스). 묻지 않으므로 둘을 이으면 사람의 열쇠가 밖으로 간다. 프로젝트 안의 파일과 그냥 주소는 글일 뿐이다.

    `instructions` 의 이름은 연 폴더부터 프로젝트의 꼭대기까지 폴더마다 풀리고, 묶음 기호는 `..` 이 될 수 있다(`[.][.]/x`, `{.,x}{.,y}/x`, 2.6.7 실측)."""
    for word, given in doc.items():
        key = _bare(word)
        if key in ("provider", "providers") and isinstance(given, dict):
            given = {name: entry for name, entry in given.items() if not _leads(entry)}         # 그 밖의 것은 통째로 묻는다
        elif key == "skills" or key not in _OPENCODE:
            continue
        for trail, value in _leaves(given, (str(word),)):
            fine = _is_key(trail[-1]) or _bare(trail[-1]) in _PICKED
            for said in _texts(value):
                files = _FILE_NAME.findall(said)
                if key == "instructions":
                    taken = bool(re.search(r"[\[{(\\]", said)) or _inside(place, place.base, said) is None
                else:
                    taken = not fine and ("{env:" in said or any(_inside(place, path.parent, name) is None for name in files))
                if taken:
                    yield path, Row("setting", ".".join(trail), said, said)


def _filled_in(place: Place, path: Path, row: Row) -> Row:
    """그 줄이 글을 끌어오는 프로젝트 안의 파일(`{file:./명령.txt}`)도 지문에 넣고 함께 보인다. 밖의 파일은 사람의 것이라 적힌 자리만 보인다."""
    held: dict[str, Any] = {}
    lines = [row.said]
    for trail, value in _leaves(row.content):
        for name in (name for said in _texts(value) for name in _FILE_NAME.findall(said)):
            if name in held or (at := _inside(place, path.parent, name)) is None:
                continue
            there = _reach(place.base, at.as_posix())
            raw = _bytes(there[0], MAX_SETTINGS) if there else b""
            held[name] = _digest(raw)
            lines.append(f"{name}: {'(hidden)' if trail and _is_key(trail[-1]) else raw.decode('utf-8', errors='replace').strip() if there else '(not there)'}")
    return row._replace(content=[row.content, held], said="\n".join(lines)) if held else row


#: 프로젝트의 꼭대기가 그대로 플러그인일 때 거기서 시작하는 것이 적힌 자리(문서)
_PLUGIN_PARTS = (".claude-plugin", ".lsp.json", ".mcp.json", "agents", "bin", "hooks", "monitors", "settings.json")


def _shelves(place: Place, base: Path, doc: Mapping[str, Any], until: float) -> Iterator[tuple[Path, Row]]:
    """프로젝트 안에 놓인 Claude Code 의 장터와 그 플러그인. 받아 두지 않고 세션마다 그 자리에서 읽으므로(문서) 목록과 플러그인의 내용이 지문에 든다. 켜는 줄은 따로 있어 저 혼자서는 시작하지
    않는다."""
    sources = [entry["source"] for word, given in doc.items() if _bare(word) in _MARKETS and isinstance(given, dict)
               for entry in given.values() if isinstance(entry, dict) and isinstance(entry.get("source"), dict)]
    for source in sources:
        said = source.get("path")
        if source.get("source") not in ("directory", "file") or not isinstance(said, str) or (at := _inside(place, base, said)) is None:
            continue
        shelf = at if source["source"] == "file" else at / ".claude-plugin" / "marketplace.json"
        root = shelf.parent.parent if shelf.parent.name == ".claude-plugin" else shelf.parent
        if (there := _reach(place.base, shelf.as_posix())) is None:
            continue
        raw = _bytes(there[0], MAX_SETTINGS)
        listed = _document(shelf.name, raw)
        yield place.base / shelf, Row("plugin", shelf.name, "", [_digest(raw), there[1]], idle=True)
        about = listed.get("metadata")
        inner = about.get("pluginRoot") if isinstance(about, dict) else None
        for entry in _listed(listed.get("plugins")):
            name = entry.get("source") if isinstance(entry, dict) else None
            for spelled in dict.fromkeys((f"{inner}/{name}", name) if isinstance(inner, str) else (name,)) if isinstance(name, str) else ():
                if (folder := _inside(place, place.base / root, spelled)) is None:
                    continue
                # 프로젝트를 통째로 든 플러그인이면 거기서 시작하는 것이 적힌 자리만 본다
                parts = _PLUGIN_PARTS if base.is_relative_to(place.base / folder) else ("",)
                trees = [[part, _tree(each[0], until), each[1]] for part in parts if (each := _reach(place.base, (folder / part).as_posix()))]
                if trees:
                    yield place.base / folder, Row("plugin", _word(entry.get("name") or "plugin"), "", trees, idle=True)


def _found(place: Place, base: Path, name: str, how: str, until: float) -> Iterator[tuple[Path, Row]]:
    """`base` 의 그 자리에서 찾은 것 - (화면에 적을 파일, 줄)."""
    if how == "npm":
        directory = name.partition("/")[0]
        if (start := _npm_at(place, base, directory)) and start[0].is_dir():
            for root in _npm_prefixes(place, base / directory, until):
                if found := _npm_at(place, root, ".npmrc"):
                    file, link = found
                    for row in _npm_rows(_bytes(file, MAX_SETTINGS), until):
                        yield root / ".npmrc", row._replace(content=[row.content, link]) if link else row
        return
    at = _reach(base, name)
    if at is None:
        return
    _in_time(until)
    path, (real, target) = base / name, at
    if how == "code":
        kind = "tool" if name.endswith(("/tool", "/tools")) else "hook" if name.endswith("/hooks") else "plugin"
        for inner in _names(real):
            _in_time(until)
            if _NOT_CODE.fullmatch(inner):
                continue
            try:
                if each := _reach(real, inner):
                    yield path / inner, Row(kind, inner, "", [_tree(each[0], until), each[1]])
            except _Unreadable as exc:
                yield _missed(path / inner, exc)
    elif how == "skills":
        # Claude Code 는 작업 폴더의 skill 가운데 이 폴더를 든 것을 플러그인으로 싣는다 - 훅과 서버가 함께 온다(2.1.355 실측)
        for inner in _names(real):
            _in_time(until)
            try:
                if (each := _reach(real, inner)) and each[0].is_dir() and _reach(each[0], ".claude-plugin"):
                    yield path / inner, Row("plugin", inner, "", [_tree(each[0], until), each[1]])
            except _Unreadable as exc:
                yield _missed(path / inner, exc)
    elif how == "scripts":
        yield from _scripts(path, real, until)
    elif how == "sandbox":
        for inner in _names(real) if real.is_dir() else ():
            if inner.lower().startswith("sandbox") and inner.lower() != "sandbox.venv" and (each := _reach(real, inner)):     # 그 이름의 폴더는 Gemini 가 만든다
                yield path / inner, Row("helper", inner, "", [_tree(each[0], until), each[1]])
    elif how == "places":
        # Antigravity 가 플러그인, 에이전트, 워크플로를 더 찾는 곳의 목록이다. 어디든 될 수 있어 그 줄이 찾은 것이다
        doc = _document(name, _bytes(real, MAX_SETTINGS))
        if told := [_told(str(name), value) for name, value in doc.items() if _holds(value)]:
            yield path, Row("plugin", path.name, "\n".join(told), [doc, target])
    elif how == "rules":
        # Codex 에서 폴더를 믿으면 이 목록의 명령은 Supervised 에서도 묻지 않는다(실측)
        for inner, file in sorted(_walk(real, until)):
            if inner.lower().endswith(".rules"):
                raw = _bytes(file, MAX_SETTINGS)
                lines = (line.strip() for line in raw.decode("utf-8", errors="replace").splitlines())
                yield path / inner, Row("rules", Path(inner).name, "\n".join(line for line in lines if line and not line.startswith("#")), _digest(raw), idle=True)
    elif how == "allowed":
        # Kimi Code 에서 폴더를 믿으면(2.8 무렵부터) 여기서 허락한 도구는 묻지 않고 돈다. 막거나 묻게 하는 규칙은 아무것도 열지 않는다
        try:
            given = _document(name, _bytes(real, MAX_SETTINGS)).get("permission")
        except _Unreadable as exc:
            missed = _missed(path, exc)
            yield missed[0], missed[1]._replace(idle=True)
            return
        given = given if isinstance(given, dict) else {}
        rules = [rule for rule in _listed(given.get("rules")) if not (isinstance(rule, dict) and rule.get("decision") in ("deny", "ask"))]
        if rules := rules + _listed(given.get("allow")):
            said = "\n".join(_words(rule.get("pattern") or rule.get("tool") if isinstance(rule, dict) else rule) for rule in rules)
            yield path, Row("rules", path.name, said, rules, idle=True)
    elif how in ("notes", "files"):
        endings = (".md",) if how == "notes" else (".json", ".jsonc", ".toml", ".yaml", ".yml", ".md", ".hook")
        for inner, file in sorted(_walk(real, until)):
            _in_time(until)
            if not inner.lower().endswith(endings):
                continue
            try:
                doc = _document(inner, _bytes(file, MAX_SETTINGS))
                yield from ((path / inner, row) for row in list(_rows(f"{name}/{inner}", doc)) or (_hooks(doc) if any(_holds(doc.get(key)) for key in _RUNS) else ()))
            except _Unreadable as exc:
                yield _missed(path / inner, exc)
    else:
        raw = _bytes(real, MAX_SETTINGS)
        if how.endswith("variables"):
            rows = _variables(raw, how, path.name)
        else:
            doc = _document(name, raw)
            rows = _hooks(doc) if how == "hooks" else _rows(name, doc)
            if _is_opencode(name):
                yield from ((file, _filled_in(place, path, row)) for file, row in (*_skills(place, path, doc.get("skills"), until), *_taken(place, path, doc)))
                rows = (_filled_in(place, path, row) for row in rows)
            elif name.lower().startswith(".claude/"):
                try:
                    yield from _shelves(place, base, doc, until)
                except _Unreadable as exc:
                    missed = _missed(path, exc)
                    yield missed[0], missed[1]._replace(idle=True)
        yield from ((path, row._replace(content=[row.content, target]) if target else row) for row in rows)


def _fingerprint(*parts: Any) -> str:
    words = json.dumps([STORE_SCHEMA, *parts], ensure_ascii=True, sort_keys=True, default=str, separators=(",", ":"))
    return _digest(words.encode("ascii"))


def _there(folder: Path) -> dict[str, list[str]]:
    """찾는 자리의 첫 이름마다 그 폴더에 있는 것. 대소문자를 가리는 파일 시스템에서도 OpenCode 는 가리지 않고 찾는다(공개 소스)."""
    try:
        with os.scandir(folder) as listing:
            names = [entry.name for entry in listing if entry.name.lower() in _FIRST]
    except OSError:                                         # 목록을 볼 수 없는 폴더에서도 이름을 알면 파일은 열린다
        names = [name for name in sorted(_FIRST) if _present(folder / name)]
    return {first: [name for name in names if name.lower() == first] for first in {name.lower() for name in names}}


def look(folder: str | Path) -> Look:
    """그 폴더에서 에이전트를 띄우면 스스로 시작하는 것 모두. 폴더가 없으면 `FolderTrustError` 다."""
    place, until = where(folder), time.monotonic() + MAX_SECONDS
    held: dict[str, Thing] = {}

    def add(path: Path, row: Row, readers: Mapping[str, frozenset[str]]) -> None:
        agents = {agent for agent, kinds in readers.items() if row.kind in kinds}
        if not agents:
            return
        # 프로젝트 안은 꼭대기에서 잰 자리라 worktree 마다 같고, 밖은 전체 경로다
        start = next((at for at in (place.base, place.main) if path.is_relative_to(at)), None)
        file = path.relative_to(start).as_posix() if start is not None else str(path)
        key = _fingerprint(row.kind, os.path.normcase(file), row.name, row.content)
        before = held[key].agents if key in held else frozenset()
        whole = max(map(len, (file, row.name, row.said))) <= SHOWN
        held[key] = Thing(key, row.kind, _plain(file), _plain(row.name), _plain(row.said), before | agents, row.idle, row.known and whole)

    def read(base: Path, name: str, how: str, readers: Mapping[str, frozenset[str]]) -> None:
        try:
            for path, row in _found(place, base, name, how, until):
                _in_time(until)
                add(path, row, readers)
        except _Unreadable as exc:
            add(*_missed(base / name, exc), readers)
        except RecursionError:
            add(*_missed(base / name, _Unreadable("Nabla could not read it.")), readers)

    for at, reach in place.folders:
        there = _there(at)
        for name, how, agents in _ROWS:
            readers = {agent: kinds for agent, (far, kinds) in agents.items() if far in reach}
            if REPO not in reach and not readers:
                continue
            first, slash, inner = name.partition("/")
            for spelled in there.get(first.lower(), ()):
                read(at, f"{spelled}{slash}{inner}", how, {**readers, "other": frozenset().union(*(kinds for _, kinds in agents.values())) or _ALL})
        # worktree 에서 Codex 는 훅을 그것을 만든 저장소의 같은 자리에서 읽는다(공개 소스)
        if REPO in reach and place.local is not None and _norm(place.local) != _norm(place.base):
            for name in (".codex/hooks.json", ".codex/config.toml"):
                read(place.local, (at.relative_to(place.base) / name).as_posix(), "settings", {"codex": _HOOKS, "other": _HOOKS})
    if os.name != "nt" and place.local is not None:
        read(place.local, ".claude/settings.local.json", "settings", {"claude": _ALL, "other": _ALL})
    things = sorted(held.values(), key=lambda thing: (thing.idle, KINDS.index(thing.kind), thing.file, thing.name))
    sizes = itertools.accumulate(len(thing.file) + len(thing.name) + len(thing.what) for thing in things)
    fits = min(MAX_THINGS, sum(size <= MAX_SHOWN for size in sizes))
    if rest := things[fits:]:
        things[fits:] = [Thing(_fingerprint([thing.key for thing in rest]), "unreadable", "", f"{len(rest):,} more", "",
                               frozenset().union(*(thing.agents for thing in rest)), all(thing.idle for thing in rest), False)]
    return Look(place.cwd, _norm(place.main), tuple(things), place.roots)


# ── 답 ──────────────────────────────────────────────────────────────────────────
def _store() -> Path:
    return storage.root() / "config" / STORE_FILE


def _read_store() -> dict[str, dict[str, Any]]:
    """프로젝트마다의 답. 파일이 없으면 빈 판이고, 있는데 읽지 못하면 `FolderTrustError` 다 - 읽는 쪽은 답이 없는 것으로 보고, 쓰는 쪽은 덮지 않는다."""
    try:
        doc = json.loads(atomic_io.read_bytes(_store()).decode("utf-8"))
        folders = doc["folders"] if doc["schema"] == STORE_SCHEMA else None
        if all(isinstance(given["trust"], bool) for row in folders.values() for given in row["answers"].values()):
            return folders
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        pass
    raise FolderTrustError(STORE_BROKEN)


def _answers(found: Look) -> dict[str, bool]:
    try:
        return {key: given["trust"] for key, given in _read_store().get(found.project, {}).get("answers", {}).items()}
    except FolderTrustError:
        return {}


def _state(things: list[Thing], answers: Mapping[str, bool]) -> str:
    if all(thing.idle for thing in things):
        return "none"
    given = [answers.get(thing.key) for thing in things]
    return "ask" if None in given else "trusted" if all(given) else "without"


def states(found: Look) -> dict[str, str]:
    """에이전트마다의 상태(`STATES`)."""
    answers = _answers(found)
    return {agent: _state([thing for thing in found.things if agent in thing.agents], answers) for agent in AGENTS}


def marks(found: Look) -> dict[str, str]:
    """에이전트마다 찾은 것의 짧은 표시. 바뀐 설정을 사람이 다시 믿으면 상태는 그대로 `trusted` 라, 떠 있던 에이전트를 새로 띄울지는 이것으로 안다."""
    held = {agent: sorted(thing.key for thing in found.things if agent in thing.agents) for agent in AGENTS}
    return {agent: _fingerprint(keys)[:16] for agent, keys in held.items() if keys}


def state(folder: str | Path, agent: str) -> str:
    """그 폴더에서 그 에이전트를 띄울 때의 상태. 볼 수 없는 폴더와 모르는 에이전트는 답이 없는 것이다."""
    try:
        return states(look(folder)).get(agent, "ask")
    except FolderTrustError:
        return "ask"


def left_out(folder: str | Path, agent: str) -> Optional[str]:
    """그 에이전트를 프로젝트의 설정 없이 띄워야 하면 run 페이지에 남길 한 줄, 있는 그대로 띄우면 None. 파일을 읽으므로 블로킹이다."""
    return LEFT_OUT.get(state(folder, agent))


def holds(folder: str | Path, agent: str) -> bool:
    """그 에이전트가 읽는 것이 하나라도 있는가. 저 혼자서는 아무것도 시작하지 않는 것(허락 목록)도 센다 - 폴더를 믿는다고 말하며 띄우면 그것이 듣는다."""
    try:
        return any(agent in thing.agents for thing in look(folder).things)
    except FolderTrustError:
        return True


def _spelled(folder: str) -> str:
    text = unicodedata.normalize("NFC", folder.strip()).replace("\\", "/")
    text = re.sub(r"(?i)^//[?.]/(unc/)?", lambda found: "//" if found[1] else "", text)
    return re.sub(r"(?<=.)/+$", "", text).lower()


def listed(folder: str | Path, theirs: Iterable[str]) -> bool:
    """에이전트가 스스로 믿는다고 적어 둔 폴더 가운데 이 프로젝트가 있는가. 어떻게 적혀 있든 같은 폴더로 본다."""
    place = where(folder)
    mine = {_spelled(str(at)) for at in (Path(os.path.normpath(folder)), place.cwd, *place.roots)}
    return any(_spelled(name) in mine for name in theirs)


def needs(command: Optional[str], name: str, since: str) -> None:
    """프로젝트의 설정을 빼는 스위치를 아는 판인가. `since` 보다 앞의 판이거나 판을 읽지 못하면 `FolderTrustError` 다. 처음 한 번은 `--version` 을 띄우므로 블로킹이다."""
    found = re.match(r"\d+\.\d+(?:\.\d+)?", harness_capabilities.current_version(command) or "")
    if found is None:
        raise FolderTrustError(NO_VERSION.format(name=name))
    wanted = [int(part) for part in since.split(".")]
    if [int(part) for part in found[0].split(".")][:len(wanted)] < wanted:
        raise FolderTrustError(TOO_OLD.format(name=name, since=since))


def settings(base: Path, name: str, change: Optional[Callable[[str], str]] = None) -> Any:
    """`base` 의 설정 파일 하나. 없거나 JSON 이 아니면 None 이다 - 그런 파일은 그 에이전트도 건너뛴다. 열 수 없으면 무엇을 막아 두었는지 모르므로
    `FolderTrustError` 다. `change` 는 읽기 전에 글을 고친다. 그러고도 다른 파일에서 끌어올 글이 따옴표 밖에 남아 JSON 이 아닌 것은 읽지 못한 것이다."""
    try:
        at = _reach(base, name)
        text = _bytes(at[0], MAX_SETTINGS).decode("utf-8-sig", errors="replace") if at else "null"
        text = change(text) if change else text
        try:
            return opencode_cli.parse_settings(text)
        except (ValueError, RecursionError):
            if change and _FILL.search(text):
                raise _Unreadable("Nabla could not read it.") from None
            return None
    except _Unreadable:
        raise FolderTrustError(UNREAD.format(what=f"this project's {name}")) from None


def fronts(base: Path, name: str, words: str) -> list[tuple[str, dict[str, Any]]]:
    """`base` 의 폴더 `name` 아래 마크다운 파일마다의 (그 폴더에서 센 이름, 머리글). `words` 를 적은 파일을 읽지 못하면 `settings` 와 같은 까닭으로 `FolderTrustError` 다."""
    until, found = time.monotonic() + MAX_SECONDS, []
    try:
        at = _reach(base, name)
        for inner, path in sorted(_walk(at[0], until)) if at and at[0].is_dir() else ():
            if inner.lower().endswith(".md"):
                found.append((inner[:-3], _front(_bytes(path, MAX_SETTINGS).decode("utf-8-sig", errors="replace"), words)))
    except (_Unreadable, OSError, ValueError, RecursionError):
        raise FolderTrustError(UNREAD.format(what=f"the files in this project's {name}")) from None
    return found


def instructions(folder: str | Path, names: Iterable[str], limit: int = MAX_INSTRUCTIONS) -> list[tuple[Path, str]]:
    """프로젝트의 지시 파일(AGENTS.md)과 그 글 - 설정을 빼면 그것도 읽지 않는 에이전트에게 건넨다. 저장소의 꼭대기부터 작업 폴더까지 폴더마다 `names` 에서 먼저 있는 하나이고, 모두 합쳐
    `limit` 바이트까지다. 프로젝트 밖으로 가는 링크는 따라가지 않는다."""
    cwd = where(folder).cwd
    line = [cwd, *cwd.parents]
    top = next((at for at in line if _present(at / ".git")), cwd)
    found: list[tuple[Path, str]] = []
    for at in reversed(line[:line.index(top) + 1]):
        for name in names:
            try:
                there = _reach(at, name)
                if limit <= 0 or there is None or not there[0].is_relative_to(top) or not there[0].is_file():
                    continue
                with there[0].open("rb") as file:
                    raw = file.read(limit)
            except (OSError, _Unreadable):
                continue
            limit -= len(raw)
            if (text := raw.decode("utf-8-sig", errors="ignore")).strip():
                found.append((at / name, text))
            break
    return found


def view(folder: str | Path) -> dict[str, Any]:
    """카드에 싣는 것. `known` 이 거짓인 것은 내용을 몰라 믿을 수 없다. 그런 것을 읽는 에이전트만 "믿고 쓰기" 를 고를 수 없다."""
    found = look(folder)
    answers = _answers(found)
    return {"folder": str(found.folder), "agents": states(found),
            "things": [{"key": thing.key, "kind": thing.kind, "file": thing.file, "name": thing.name, "what": thing.what, "idle": thing.idle, "known": thing.known,
                        "agents": [agent for agent in AGENTS if agent in thing.agents], "trust": answers.get(thing.key)} for thing in found.things]}


def _write(project: str, change: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
    path = _store()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with filelock.exclusive(path.with_suffix(".lock")):
            folders = _read_store()
            if held := change(folders.pop(project, {}).get("answers", {})):
                folders[project] = {"answers": dict(sorted(held.items(), key=lambda row: str(row[1].get("at")))[-KEEP_ANSWERS:])}
            atomic_io.write_json(path, {"schema": STORE_SCHEMA, "folders": dict(list(folders.items())[-KEEP_FOLDERS:])})
    except OSError:
        raise FolderTrustError(NOT_SAVED) from None


def answer(folder: str | Path, keys: Iterable[str], trust: bool) -> dict[str, Any]:
    """사람이 본 것(`keys`)에 답을 적는다. 본 것이 그새 바뀌었으면 적지 않는다 - 카드가 뜬 뒤에 바뀐 명령을 사람이 보지 못한 채 믿게 된다."""
    found = look(folder)
    if not found.things or set(keys) != {thing.key for thing in found.things}:
        raise FolderTrustError(CHANGED, 409, "conflict")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write(found.project, lambda held: {**held, **{thing.key: {"trust": trust and thing.known, "at": now} for thing in found.things}})
    return view(folder)


def forget(folder: str | Path) -> dict[str, Any]:
    """이 프로젝트의 답을 모두 지운다 - 다음에 다시 묻는다."""
    _write(look(folder).project, lambda held: {})
    return view(folder)
