"""에이전트의 CLI 가 스스로 읽는 사용자 범위 지시 파일 — 에이전트 상세 System prompt 구역이 Nabla 의 글(soul) 위에 읽기 전용으로 보인다(D692).

Nabla 가 더하는 글(`agent_prompts`)만 보이면 설치한 CLI 에이전트의 칸은 비어 있어, 사람이 그 에이전트가 실제로 받는 지시를 볼 길이 없었다.
CLI 는 자기 기본 프롬프트에 사용자 홈의 지시 파일(CLAUDE.md · AGENTS.md · SOUL.md …)을 얹는다. 그 파일을 하네스마다 맞는 자리에서 읽는다.

- **자리는 고정 표(`HARNESSES`)에서만 나온다.** 요청은 에이전트 id 하나뿐이고 경로를 받지 않는다. 홈 · 설정 폴더는 하네스 인벤토리와 같은 맥락
  (`harness_inventory._ctx` - 그 에이전트의 환경 · 계정 폴더)으로 푼다. 명령은 띄우지 않으니 스크래치 폴더(`context_for`)는 쓰지 않는다.
- **쓰지 않는다.** 여러 파일이 주인의 `harness install` 이 배포하고 덮어쓰는 사본이다. 이 모듈에는 쓰는 코드가 없다.
- **글은 기록하지 않는다.** 파일 글은 응답에만 싣고 로그 · 감사에 남기지 않는다.

후보의 꼴은 셋이다. `File` 은 있으면 읽는 한 편, `FirstOf` 는 앞에서부터 한 편만 읽는 묶음(Codex 의 `AGENTS.override.md` 가
`AGENTS.md` 를 갈음한다 - 빈 편을 건너뛰는지는 CLI 마다 다르다), `Folder` 는 그 안의 `*.md` 를 경로 이름 차례로 읽는 폴더(Claude Code 의 `rules/`)다.
"""
from __future__ import annotations

import codecs
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Optional, Union

from backend import api_errors, harness_inventory, read_scope, roster
from backend.harness_inventory import agy, gemini, hermes, kimi, prime_agent, safe
from backend.harness_inventory.context import Ctx, InventoryError

#: 한 편에서 화면에 싣는 글의 상한. 넘으면 앞부분만 싣고 `truncated` 다.
MAX_TEXT_BYTES = 256 * 1024
#: 폴더 후보(`rules/`) 하나에서 싣는 편 수 · 글 바이트(편마다 `MAX_TEXT_BYTES` 까지 센다) · 들어간 폴더와 `*.md` 편의 상한(그 밖의 항목은 세지 않는다 - `.md` 가 아닌 수천 항목 뒤의 규칙이 "0 more" 로 사라지지 않게) - 넘으면 나머지는 `notShown` 에 센다.
#: 이 보기는 다른 에이전트의 폴더도 훑으므로(`sharedWith`) 한 폴더가 모든 에이전트의 화면을 붙잡지 못하게 한다.
MAX_FOLDER_FILES = 200
MAX_FOLDER_BYTES = 2 * 1024 * 1024
MAX_FOLDER_ENTRIES = 5000

#: API 에이전트의 system 칸은 Nabla 의 소속 한 줄(`identity.NABLA_IDENTITY`)이고 Nabla 의 글이 그 뒤에 선다
API_NOTE = "This agent has no instruction file. Nabla sends it a short line saying it runs on Nabla, followed by Nabla's prompt below."
UNKNOWN_NOTE = "Nabla doesn't know where this CLI keeps its instructions."
WSL_NOTE = "Nabla doesn't read instruction files for agents that run inside WSL yet."
CURSOR_NOTE = "Cursor has no user-level instruction file. It reads AGENTS.md and .cursor/rules in project folders."
DSH_NOTE = "This agent's prompt is part of its build, so it reads no instruction file."
#: 격리 하네스(D111)로 도는 에이전트의 줄. 격리 실행은 일회용 홈에서 돌고 Nabla 의 맥락을 그 홈의 CLAUDE.md · AGENTS.md 로 쓴다(`isolation.py`),
#: 채팅 엔진은 격리 하네스를 돌리지 않는다(`chat_engine.basic_target` · `_build` 의 `isolated_harness` 거절)
ISOLATION_NOTE = ("In agent teams and runs, this agent starts in an isolated home that doesn't load these files. "
                  "Nabla gives it its own instructions instead.")
#: 채팅 엔진도 그 에이전트를 거절할 때 덧붙인다 - Studio(명세 v2)의 `base_layer: inherit` 편은 팀에서는 격리지만 Chat 이 그 계정 홈으로 돌린다
ISOLATION_CHAT = " Chat doesn't run it."
#: Claude Code 는 작업 폴더 위 폴더마다의 `.claude/CLAUDE.md` 를 싣는다 - 설정 폴더를 옮긴 에이전트도 홈 아래에서 일하면 홈의 파일을 받는다
HOME_CLAUDE_WHEN = "Also loaded when Claude Code works in a folder under your home folder."
#: 머리말(front matter)에 `paths:` 가 있는 Claude Code 규칙 - 그 경로 무늬에 맞는 파일을 다룰 때만 싣는다
PATH_RULE_WHEN = "Loaded only for matching files."
#: 머리말을 찾는 앞부분의 상한
FRONT_MATTER_BYTES = 16 * 1024
#: 원격 공유 위의 후보(`ignored`) - 열면 그 서버로 인증(SMB · NTLM)이 나간다
NETWORK = "It is in a network folder, so Nabla doesn't open it."


@dataclass(frozen=True)
class File:
    label: str
    path: Path
    #: 있으면 CLI 의 기본 프롬프트를 갈음한다(Pi 계열의 `SYSTEM.md`) — 안내 문장이 달라진다
    replaces_builtin: bool = False
    #: CLI 가 언제 싣는가 한 문장(늘 싣으면 None) - 줄의 설명으로 보인다
    when: Optional[str] = None
    #: 참이면 없을 때 `Not present` 줄에 들지 않는다(조건부로 싣는 파일)
    hide_missing: bool = False


@dataclass(frozen=True)
class FirstOf:
    files: tuple[File, ...]
    #: 참이면 글이 든(공백뿐이 아닌) 첫 편이 이기고 빈 편은 건너뛴다(Codex). 거짓이면 있는 첫 편이 이긴다 - 비었어도(Pi · Prime Agent 의 소스,
    #: OpenCode 의 문서는 "없으면" 이라고만 쓴다)
    skip_empty: bool = False


@dataclass(frozen=True)
class Folder:
    label: str
    path: Path
    recursive: bool = False
    #: 참이면 머리말에 `paths:` 가 있는 편을 `PATH_RULE_WHEN` 으로 적는다(Claude Code 의 규칙)
    path_rules: bool = False


Candidate = Union[File, FirstOf, Folder]


@dataclass(frozen=True)
class Harness:
    name: str
    candidates: Callable[[Ctx], list[Candidate]]
    #: 정해진 안내(사용자 범위 파일이 없는 하네스). 없으면 기본 프롬프트 문장이다
    note: Optional[str] = None
    #: 격리 모드의 Nabla 실행이 홈을 통째로 갈아 이 표의 파일을 하나도 싣지 않는가(어댑터가 설정 폴더와 HOME · USERPROFILE 을 함께 옮기거나,
    #: OpenCode 처럼 설정 폴더를 옮기고 홈의 남은 자리를 벤더 스위치로 끈다 - D721). Hermes 의 격리 홈은 기억을 비우고 SOUL 은 Hermes 기본 골격뿐이다.
    #: Kimi 는 KIMI_CODE_HOME 만 옮겨 `~/.agents/AGENTS.md` 가 남으므로 들지 않는다
    isolates: bool = False


@dataclass(frozen=True)
class Found:
    """후보 하나를 이 기계에서 푼 것. 없는 폴더의 자리는 `path` 가 None 이고 `shown` 이 `<폴더>/*.md` 꼴이다."""

    label: str
    path: Optional[Path]
    shown: str
    #: None 은 재지 않았다는 뜻이다(원격 공유 위의 후보)
    exists: Optional[bool]
    skipped_for: Optional[str] = None
    #: 읽지 않는 까닭 한 문장(`NETWORK` …). 화면은 `Not read: <경로>. <까닭>` 으로 쓴다
    ignored: Optional[str] = None
    when: Optional[str] = None
    replaces_builtin: bool = False

    @property
    def read(self) -> bool:
        return self.exists is True and self.skipped_for is None and self.ignored is None


def _same_folder(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _claude(ctx: Ctx) -> list[Candidate]:
    default = ctx.home / ".claude"
    base = ctx.env_path("CLAUDE_CONFIG_DIR") or default
    out: list[Candidate] = [File("User instructions", base / "CLAUDE.md"), Folder("Rule", base / "rules", recursive=True, path_rules=True)]
    if not _same_folder(base, default):
        out.append(File("Home folder instructions", default / "CLAUDE.md", when=HOME_CLAUDE_WHEN, hide_missing=True))
    return out


def _codex(ctx: Ctx) -> list[Candidate]:
    base = ctx.env_path("CODEX_HOME") or ctx.home / ".codex"
    return [FirstOf((File("Override instructions", base / "AGENTS.override.md"), File("User instructions", base / "AGENTS.md")), skip_empty=True)]


def _switch_on(ctx: Ctx, name: str) -> bool:
    return (ctx.env.get(name) or "").strip().lower() in ("1", "true")


def _opencode(ctx: Ctx) -> list[Candidate]:
    config = ctx.env_path("XDG_CONFIG_HOME") or ctx.home / ".config"
    own = File("User instructions", config / "opencode" / "AGENTS.md")
    if _switch_on(ctx, "OPENCODE_DISABLE_CLAUDE_CODE_PROMPT") or _switch_on(ctx, "OPENCODE_DISABLE_CLAUDE_CODE"):
        return [own]                                # OpenCode 문서의 두 스위치 - Claude Code 의 CLAUDE.md 를 읽지 않는다
    return [FirstOf((own, File("Claude Code instructions", ctx.home / ".claude" / "CLAUDE.md")))]


def _agy(ctx: Ctx) -> list[Candidate]:
    home, config = agy._home(ctx) / ".gemini", agy._config_dir(ctx)
    return [File("User instructions", home / "GEMINI.md"), File("User instructions", home / "AGENTS.md"),
            File("User instructions", config / "GEMINI.md"), File("User instructions", config / "AGENTS.md"),
            Folder("Rule", config / "rules")]


def _gemini(ctx: Ctx) -> list[Candidate]:
    return [File("User instructions", gemini.settings_file(ctx).parent / "GEMINI.md")]


def _kimi(ctx: Ctx) -> list[Candidate]:
    return [File("User instructions", kimi._home(ctx) / "AGENTS.md"),
            File("Shared agent instructions", ctx.home / ".agents" / "AGENTS.md")]


def _grok(ctx: Ctx) -> list[Candidate]:
    base = ctx.env_path("GROK_HOME") or ctx.home / ".grok"
    return [File("User instructions", base / "AGENTS.md"), Folder("Rule", base / "rules"),
            File("Claude Code instructions", ctx.home / ".claude" / "CLAUDE.md")]


def _hermes(ctx: Ctx) -> list[Candidate]:
    # 프로필을 고르는 `hermes._home` 은 홈을 풀고(`resolve`) `active_profile` 을 읽는다 - 원격 공유면 그 전에 멈추고 그 폴더를 그대로 보인다
    env_home, native = ctx.env_path("HERMES_HOME"), hermes._native_root(ctx)
    remote = next((p for p in (env_home, native) if p is not None and _remote(p)), None)
    home = remote or hermes._home(ctx)
    return [File("Soul", home / "SOUL.md"), File("Memory", home / "memories" / "MEMORY.md"),
            File("About you", home / "memories" / "USER.md")]


def _droid(ctx: Ctx) -> list[Candidate]:
    base = (ctx.env_path("FACTORY_HOME_OVERRIDE") or ctx.home) / ".factory"
    return [File("User instructions", base / "AGENTS.md"),
            File("Shared agent instructions", ctx.home / ".agents" / "AGENTS.md")]


def _devin(ctx: Ctx) -> list[Candidate]:
    base = (ctx.env_path("APPDATA") or ctx.home / "AppData" / "Roaming") / "devin"
    return [File("User instructions", base / "AGENTS.md"), File("User instructions", base / "AGENT.md"),
            File("Local instructions", base / "AGENTS.local.md"),
            File("Claude Code instructions", ctx.home / ".claude" / "CLAUDE.md")]


def _pi_style(base: Path, context: tuple[str, ...]) -> list[Candidate]:
    """Pi 와 그 갈래(Prime Agent) — `SYSTEM.md` 가 기본 프롬프트를 갈음하고 `APPEND_SYSTEM.md` 가 덧붙고, 지시 파일은 처음으로 있는 한 편이다."""
    return [File("System prompt", base / "SYSTEM.md", replaces_builtin=True),
            File("Added to the system prompt", base / "APPEND_SYSTEM.md"),
            FirstOf(tuple(File("User instructions", base / name) for name in context))]


def _pi(ctx: Ctx) -> list[Candidate]:
    base = ctx.env_path("PI_CODING_AGENT_DIR") or ctx.home / ".pi" / "agent"
    return _pi_style(base, ("AGENTS.override.md", "AGENTS.md", "CLAUDE.md"))


def _prime_agent(ctx: Ctx) -> list[Candidate]:
    return _pi_style(prime_agent._dir(ctx), ("AGENTS.md", "CLAUDE.md"))


def _none(ctx: Ctx) -> list[Candidate]:
    return []


HARNESSES: dict[str, Harness] = {
    "claude": Harness("Claude Code", _claude, isolates=True),
    "codex": Harness("Codex", _codex, isolates=True),
    "opencode": Harness("OpenCode", _opencode, isolates=True),
    "agy": Harness("Antigravity", _agy, isolates=True),
    "gemini": Harness("Gemini CLI", _gemini),
    "cursor": Harness("Cursor", _none, CURSOR_NOTE),
    "cursor-agent": Harness("Cursor", _none, CURSOR_NOTE),
    "kimi": Harness("Kimi", _kimi),
    "grok": Harness("Grok Build", _grok, isolates=True),
    "hermes": Harness("Hermes", _hermes, isolates=True),
    "droid": Harness("Droid", _droid),
    "devin": Harness("Devin", _devin),
    "prime-agent": Harness("Prime Agent", _prime_agent),
    "pi": Harness("Pi", _pi),
    "dsh": Harness("dsh", _none, DSH_NOTE),
}


def family_of(doc: dict[str, Any]) -> Optional[str]:
    """인벤토리의 판정 그대로 — 인벤토리 수집기가 아직 없는 Pi 만 실행 파일 이름과 카탈로그 행(`roster.harness_row`)의 id 로 더 찾는다."""
    family = harness_inventory.family_of(doc)
    if family is None and doc.get("runtime") == "cli":
        names = {(safe.exe_name(roster.command_of(doc)) or "").lower(), (roster.harness_row(doc) or {}).get("id")}
        if "pi" in names:
            return "pi"
    return family


def _harness(doc: dict[str, Any]) -> tuple[Optional[str], Optional[Harness], Optional[str]]:
    """(하네스 이름, 표의 행, 행이 없을 때의 안내)."""
    if doc.get("runtime") not in ("cli", "dsh"):
        return None, None, API_NOTE
    if (doc.get("engine") or {}).get("wsl_distro"):
        return None, None, WSL_NOTE
    family = family_of(doc)
    if family not in HARNESSES:
        return None, None, UNKNOWN_NOTE
    return family, HARNESSES[family], None


def _shown(path: Path, home: Path) -> str:
    """홈 아래면 `~` 로 줄인 후보 경로. 링크를 풀지 않는다 - CLI 가 여는 경로 그대로이고, 원격 경로에도 아무것도 묻지 않는다(글자만 다룬다)."""
    full, base = os.path.abspath(path), os.path.abspath(home).rstrip("\\/")
    if os.path.normcase(full) == os.path.normcase(base):
        return "~"
    if os.path.normcase(full).startswith(os.path.normcase(base + os.sep)):
        return "~/" + full[len(base) + 1:].replace(os.sep, "/")
    return str(path)


def _has_text(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return bool(f.read(MAX_TEXT_BYTES).strip())
    except OSError:
        return False


def _remote(path: Path) -> bool:
    """원격 공유로 이어지는 경로인가 - 표기 · 네트워크 드라이브 · 길 위의 링크를 서버에 닿지 않고 잰다(`accounts.leads_to_network`). 모든 후보를 열기 전에 묻는다."""
    from backend.accounts import store as accounts

    return accounts.leads_to_network(accounts._plain_target(str(path)))


def _has_paths(path: Path) -> bool:
    """머리말(첫 줄 `---` 부터 다음 `---` 까지)에 `paths:` 열쇠가 있는가."""
    try:
        with path.open("rb") as f:
            head = f.read(FRONT_MATTER_BYTES).decode("utf-8-sig", errors="replace").splitlines()
    except OSError:
        return False
    if not head or head[0].strip() != "---":
        return False
    for line in head[1:]:
        if line.strip() == "---":
            return False
        if line.split(":", 1)[0].strip() == "paths" and ":" in line and not line[:1].isspace():
            return True
    return False


def _entries(folder: Path) -> list[tuple[Path, bool]]:
    """(경로, 폴더인가) - 폴더 이름 뒤에 `/` 를 붙인 이름 차례라, 깊이 우선으로 돌면 전체 상대 경로의 이름 차례가 된다.
    원격 공유로 가는 링크는 따라가지 않고 건너뛴다(`is_dir` 이 링크를 따라 서버에 닿기 전에 잰다)."""
    rows: list[tuple[Path, bool]] = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                if (e.is_symlink() or e.is_junction()) and _remote(Path(e.path)):
                    continue
                rows.append((Path(e.path), e.is_dir()))
    except OSError:
        return []
    return sorted(rows, key=lambda row: row[0].name.lower() + ("/" if row[1] else ""))


@dataclass(frozen=True)
class Walk:
    files: list[Path]
    #: 상한에 걸려 싣지 않은 `*.md` 의 수. `exact` 가 거짓이면 항목 상한에서 세기를 멈춘 하한이다
    more: int
    exact: bool


def _walk(folder: Folder) -> Walk:
    """폴더 안의 `*.md` 를 경로 이름 차례로. 링크(심볼릭 링크 · junction)는 Claude Code 처럼 따라가되 실경로마다 한 번만 들어간다 - 도는 링크로 끝없이
    내려가지 않는다. 앞에서부터 `MAX_FOLDER_FILES` 편 · 글 `MAX_FOLDER_BYTES` 까지 싣고 나머지는 센다(`MAX_FOLDER_ENTRIES` 항목을 넘으면 세기도 멈춘다)."""
    taken: list[Path] = []
    budget, more, scanned, full = MAX_FOLDER_BYTES, 0, 0, False
    visited = {_key(folder.path)}
    stack = [iter(_entries(folder.path))]
    while stack:
        row = next(stack[-1], None)
        if row is None:
            stack.pop()
            continue
        path, is_dir = row
        if is_dir or path.name.lower().endswith(".md"):
            scanned += 1
            if scanned > MAX_FOLDER_ENTRIES:
                return Walk(taken, more, exact=False)
        if is_dir:
            if folder.recursive and (key := _key(path)) not in visited:
                visited.add(key)
                stack.append(iter(_entries(path)))
            continue
        if not path.name.lower().endswith(".md") or not path.is_file():
            continue
        try:
            size = min(path.stat().st_size, MAX_TEXT_BYTES)
        except OSError:
            size = 0
        full = full or len(taken) >= MAX_FOLDER_FILES or size > budget
        if full:
            more += 1
        else:
            taken.append(path)
            budget -= size
    return Walk(taken, more, exact=True)


@dataclass(frozen=True)
class Resolved:
    found: list[Found]
    #: 상한에 걸려 싣지 않은 폴더 후보의 나머지 - `{path, count, exact}`
    not_shown: list[dict[str, Any]]


def _resolve(ctx: Ctx, candidates: list[Candidate], name: str) -> Resolved:
    out: list[Found] = []
    not_shown: list[dict[str, Any]] = []
    for candidate in candidates:
        match candidate:
            case File(label, path, _) if _remote(path):
                out.append(Found(label, path, _shown(path, ctx.home), None, ignored=NETWORK))
            case Folder(label, path) if _remote(path):
                out.append(Found(label, None, f"{_shown(path, ctx.home)}/*.md", None, ignored=NETWORK))
            case File(label, path, replaces, when, hide_missing):
                exists = path.is_file()
                if exists or not hide_missing:
                    out.append(Found(label, path, _shown(path, ctx.home), exists, when=when, replaces_builtin=replaces))
            case Folder(label, path):
                walk = _walk(candidate) if path.is_dir() else Walk([], 0, True)
                out += [Found(label, p, _shown(p, ctx.home), True, when=PATH_RULE_WHEN if candidate.path_rules and _has_paths(p) else None)
                        for p in walk.files] or [Found(label, None, f"{_shown(path, ctx.home)}/*.md", False)]
                if walk.more or not walk.exact:
                    not_shown.append({"path": _shown(path, ctx.home), "count": walk.more, "exact": walk.exact})
            case FirstOf(files, skip_empty):
                winner: Optional[str] = None
                unsure = False
                for file in files:
                    if _remote(file.path):
                        out.append(Found(file.label, file.path, _shown(file.path, ctx.home), None, ignored=NETWORK))
                        unsure = winner is None
                        continue
                    found = Found(file.label, file.path, _shown(file.path, ctx.home), file.path.is_file())
                    if found.exists and unsure:
                        found = replace(found, ignored=f"{name} may read the file in the network folder above instead.")
                    elif found.exists and winner is not None:
                        found = replace(found, skipped_for=winner)
                    elif found.exists and skip_empty and not _has_text(file.path):
                        found = replace(found, ignored=f"{name} skips it because it is empty.")
                    elif found.exists:
                        winner = found.shown
                    out.append(found)
    return Resolved(out, not_shown)


def _found(doc: dict[str, Any]) -> Resolved:
    family, harness, _ = _harness(doc)
    if harness is None:
        return Resolved([], [])
    ctx = harness_inventory._ctx(doc, family, Path.home())
    return _resolve(ctx, harness.candidates(ctx), harness.name)


def _key(path: Path) -> str:
    try:
        return os.path.normcase(str(path.resolve()))
    except OSError:
        return os.path.normcase(str(path))


def _isolated(doc: dict[str, Any], harness: Harness) -> bool:
    """팀 · 실행에서 격리 홈으로 도는가."""
    from backend.executor.adapters.isolation import INHERIT

    return harness.isolates and roster.default_harness_mode(doc) != INHERIT


def _chat_refuses(doc: dict[str, Any]) -> bool:
    """채팅 엔진이 격리 하네스라 거절하는가 - `chat_engine._build` 와 같은 규칙(명세 v2 는 `harness_mode`, 그 밖은 기본 하네스 방식)."""
    from backend.executor.adapters.isolation import ISOLATED

    if doc.get("schema") == roster.SPEC_VERSION:
        return doc.get("harness_mode") == ISOLATED
    return roster.default_harness_mode(doc) == ISOLATED


def _never_reads(doc: dict[str, Any], harness: Harness) -> bool:
    """이 PC 의 파일을 어디서도 싣지 않는다 - 팀에서 격리이고 Chat 도 돌리지 않는다. 그런 편은 다른 에이전트의 `sharedWith` 에 세지 않는다."""
    return _isolated(doc, harness) and _chat_refuses(doc)


def _readers(exclude: str) -> dict[str, list[dict[str, str]]]:
    """다른 로스터 에이전트가 실제로 읽는 파일 → 그 에이전트들. 판을 못 푸는 에이전트는 건너뛴다 — 이 표는 덧말이다.
    격리 하네스로 도는 에이전트는 Nabla 에서 이 파일들을 읽지 않으므로 세지 않는다."""
    out: dict[str, list[dict[str, str]]] = {}
    for doc in roster.list_agents():
        agent_id = str(doc.get("id") or "")
        if not agent_id or agent_id == exclude:
            continue
        try:
            _, harness, _ = _harness(doc)
            if harness is None or _never_reads(doc, harness):
                continue
            found = _found(doc).found
        except (InventoryError, ValueError, OSError, AttributeError, TypeError):
            continue                               # 손으로 고친 로스터 한 편이 모든 에이전트의 보기를 깨지 않게
        for f in found:
            if f.read and f.path is not None:
                out.setdefault(_key(f.path), []).append({"id": agent_id, "name": str(doc.get("name") or agent_id)})
    return out


def _read_text(path: Path) -> tuple[Optional[str], bool]:
    """(앞 `MAX_TEXT_BYTES` 의 글, 잘렸는가). 끝에서 잘린 여러 바이트 글자는 싣지 않는다(디코더가 남긴다)."""
    with path.open("rb") as f:
        data = f.read(MAX_TEXT_BYTES + 1)
    truncated = len(data) > MAX_TEXT_BYTES
    decoder = codecs.getincrementaldecoder("utf-8-sig")(errors="replace")
    return decoder.decode(data[:MAX_TEXT_BYTES], final=not truncated), truncated


def _file_json(found: Found, readers: dict[str, list[dict[str, str]]]) -> dict[str, Any]:
    body: dict[str, Any] = {"label": found.label, "path": found.shown, "exists": found.exists, "bytes": None, "text": None,
                            "truncated": False, "sharedWith": [], "skippedFor": found.skipped_for, "ignored": found.ignored, "when": found.when,
                            "error": None}
    if not found.exists or found.path is None:
        return body
    try:
        body["bytes"] = found.path.stat().st_size
        if found.read:
            body["text"], body["truncated"] = _read_text(found.path)
    except OSError:
        body["error"] = "Could not read this file"
        return body
    if found.read:
        body["sharedWith"] = readers.get(_key(found.path), [])
    return body


def view(agent_id: str) -> dict[str, Any]:
    """화면이 받는 모양. 에이전트가 없으면 KeyError.

    한 읽기 범위(`read_scope`) 안에서 돈다 - 같이 읽는 쪽을 세며 로스터의 에이전트마다 모델 목록(가용성 · 로그인 판정)을 다시 내지 않게."""
    with read_scope.scope():
        return _view(agent_id)


def _view(agent_id: str) -> dict[str, Any]:
    doc = roster.get_agent(agent_id)
    if doc is None:
        raise KeyError(agent_id)
    family, harness, note = _harness(doc)
    _, inherited = harness_inventory.resolved_account_doc(doc)
    head = {"agent_id": agent_id, "name": harness.name if harness else None, "family": family, "files": [], "notShown": [],
            "inherited_from": inherited,
            "isolation": (ISOLATION_NOTE + (ISOLATION_CHAT if _chat_refuses(doc) else "")
                          if harness is not None and _isolated(doc, harness) else None)}
    if harness is None:
        return {**head, "note": note}
    try:
        resolved = _found(doc)
    except (InventoryError, ValueError) as exc:      # 못 읽은 까닭(`InventoryError`)과 못 쓰는 계정(`AccountError`)은 제 문장을 낸다
        return {**head, "note": api_errors.own_detail(exc, fallback="Nabla couldn't determine this agent's settings location.", context="agent settings")}
    except PermissionError:
        return {**head, "note": "Nabla couldn't read this agent's settings (PermissionError)."}
    except OSError:
        return {**head, "note": "Nabla couldn't read this agent's settings."}
    found = resolved.found
    readers = _readers(agent_id) if any(f.read for f in found) else {}
    replaced = next((f for f in found if f.read and f.replaces_builtin), None)
    if harness.note:
        note = harness.note
    elif replaced is not None:
        note = f"{harness.name} uses {replaced.path.name} in place of its built-in prompt."
    else:
        note = f"{harness.name} also uses its own built-in prompt, which it does not show."
    return {**head, "files": [_file_json(f, readers) for f in found], "notShown": resolved.not_shown, "note": note}
