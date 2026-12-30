"""CLI 설정 오염 방지 — 격리된 config/home 디렉토리를 만든다.

각 CLI 는 홈의 config 디렉토리에서 (a) OAuth 크레덴셜과 (b) 개인 컨텍스트 파일
(CLAUDE.md / AGENTS.md)을 함께 읽는다. 우리는 throwaway 디렉토리에
**크레덴셜만** 복사하고 컨텍스트 파일은 두지 않아서, 개인 프로젝트 지시가 실험 노드에
주입되는 것을 막는다(OAuth 는 유지).

한계: 토큰은 실행 시점에 복사한 스냅샷이다. 만료·회전 시 격리 dir 안에서 refresh 된다.
완전 격리가 불가능한 부분(예: agy 는 HOME 을 통째로 바꿔야 함)은 README 에 문서화.
"""
from __future__ import annotations

import hashlib
import json
import ntpath
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import threading
import time
import tomllib
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from backend import _winexec, atomic_io, hostpath
from backend.executor.adapters import grok_settings
from backend.executor.adapters.cli_common import agy_env, clean_env, grok_env

# ── 하네스 모드(D111, S8) ──────────────────────────────────────────────
# `inherit` = 데스크탑 에이전트가 **자기 하네스 그대로** 돈다(개인 설정·훅·MCP·스킬·메모리).
# Nabla 가 얹는 것은 그 호출에만 실리는 역할 하나이고 사용자의 실제 하네스 파일에는 아무것도 쓰지 않는다.
# `isolated` = 지금까지의 동작 — 격리 홈·차단 플래그 넷(AGENTS.md 불변식 7 은 이 경로에 계속 산다).
INHERIT = "inherit"
ISOLATED = "isolated"
HARNESS_MODES = (INHERIT, ISOLATED)
PTY_ISOLATED_ERROR = "PTY transport does not support isolated harnesses. Choose headless transport or inherit mode."
AMBIGUOUS_RESUME_ERROR = "Cannot resume this conversation: the legacy token identifies only the most recent CLI session."


def harness_mode_of(node_spec: dict | None) -> str:
    """해소된 노드의 `harness_mode`. `composite.resolve_agents` 가 로스터 기본값(`roster.default_harness_mode`)을
    심고 노드 값이 이긴다. 없으면 격리다 — raw 모델 노드·옛 팀·프로브가 그 경우이고 격리는 종전 그대로다."""
    return INHERIT if (node_spec or {}).get("harness_mode") == INHERIT else ISOLATED


def isolation_args(family: str, *, skills_dir: Path | str | None = None,
                   codex_skill_config: str | None = None) -> list[str]:
    """헤드리스 CLI의 격리 인자. 프로브는 임시 경로를 기록하지 않도록 자리표시자를 넘긴다."""
    if family == "claude":
        # HOME 격리만으로 프로젝트 지시를 못 막는다. 격리 설정의 user 소스만 읽힌다(D20).
        return ["--strict-mcp-config", "--disable-slash-commands", "--setting-sources", "user"]
    if family == "codex":
        # 사용자 설정·프로젝트 AGENTS.md·OS 실홈 스킬 발견을 각각 막는다(D20). 플러그인은 격리 노드가 쓰지 않는데, 켜 두면 호출마다 플러그인 저장소를 git 으로
        # 받아 온다 - 아래 `isolated_codex_home` 이 그 사본을 매번 지우기 때문이다. 호출마다 CPU 약 5초와 git 프로세스 여럿이었다(2026-12-25 실측, 0.179.0, D853).
        return ["--ignore-user-config", "-c", "project_doc_max_bytes=0",
                "-c", "features.skip_host_skill_discovery=true", "-c", "features.plugins=false",
                "-c", codex_skill_config if codex_skill_config is not None else isolated_codex_skill_config()]
    if family == "kimi":
        # 빈 디렉터리로 user·project 스킬 자동 발견을 대체한다.
        if isinstance(skills_dir, Path):
            skills_dir.mkdir(exist_ok=True)
        if skills_dir is None:
            raise ValueError("Kimi CLI isolation requires an empty skills directory")
        return ["--skills-dir", str(skills_dir)]
    if family == "grok":
        return ["--no-memory"]
    return []


def set_shell_home(env: dict[str, str], home: Path) -> None:
    """POSIX와 Windows 양쪽의 자식 프로세스 홈 탐색을 같은 격리 홈으로 보낸다."""
    env["HOME"] = str(home)
    if sys.platform == "win32":
        env["USERPROFILE"] = str(home)
        env["HOMEDRIVE"], env["HOMEPATH"] = ntpath.splitdrive(str(home))


# 벤더 호환 계층 차단의 **2차 방어**(D89). 1차는 HOME 격리(isolated_grok_shell_home)다 —
# grok 은 `~/.claude/*` 를 HOME 기준으로 따로 읽으므로 GROK_HOME 만으로는 안 막힌다.
#
# 이름은 `grok inspect --json` 의 `externalCompat.cells` 로 잰다(모델 호출이 없어 과금 0). 그 표가 호환 층의 칸
# (vendor × surface)과 각 칸이 어디서 꺼졌는지(`source: env`)를 말한다. 2026-09-28 실측(grok 1.0.13, 이 기계,
# 어댑터와 같은 환경): 칸은 열셋이고 아래 열셋 이름이 전부 `enabled: false · source: env` 로 읽혔다.
# codex 는 sessions 한 칸뿐이다 — `GROK_CODEX_SKILLS_ENABLED` 같은 이름은 바이너리에 문자열로 있어도 칸이 없다.
# ⚠️ **칸이 없는 이름을 여기 늘려 적지 말 것** — 조용히 무시돼서 "막았다"는 착각만 만든다. 2026-08-12 판에는
# 넷(MCPS·SKILLS × claude·cursor)뿐이었고 그때 `GROK_CLAUDE_RULES_ENABLED` 는 헛짚은 이름이었다. 판이 오르며 생겼다.
# 같은 실측에서 스위치 없이 HOME 격리만으로도 개인 지시·권한·스킬·훅·MCP 가 0건이었다 — 이 표는 grok 이 훗날
# HOME 아닌 경로를 보게 바뀌어도 남는 두 번째 줄이다.
_COMPAT_OFF: dict[str, str] = {
    f"GROK_{vendor}_{surface}_ENABLED": "false"
    for vendor, surfaces in (
        ("CLAUDE", ("SKILLS", "RULES", "AGENTS", "MCPS", "HOOKS", "SESSIONS")),
        ("CURSOR", ("SKILLS", "RULES", "AGENTS", "MCPS", "HOOKS", "SESSIONS")),
        ("CODEX", ("SESSIONS",)),
    )
    for surface in surfaces
}

#: 격리 홈을 **원래 환경 위에** 얹는 가족(D721) - 실제 프로필 · 설정 위치를 그 실행의 환경(`cli.env` · `acp.env` 를 얹은 것)과 argv 에서 찾으므로,
#: 부르는 쪽은 그 환경을 먼저 만들어 `env` 로 넘기고 결과 위에 다시 아무것도 얹지 않는다(얹으면 `HERMES_HOME` 같은 값이 격리를 되돌린다)
SOURCE_ENV_FAMILIES = frozenset({"hermes", "opencode"})


#: 격리로 도는 Claude Code 에만 싣는 스위치(D853). 자동 메모리는 한 실행이 남긴 글을 다음 실행이 읽게 하는 자리라 격리와 맞지 않는다(그 안내도 요청마다 실린다).
#: 터미널 제목은 헤드리스 호출에서 아무도 보지 않는데 호출마다 모델 요청 둘을 더 만든다(2026-12-25 실측, 2.1.355).
CLAUDE_ISOLATION_ENV = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDE_CODE_DISABLE_TERMINAL_TITLE": "1"}
#: Kimi Code 가 도는 동안 바뀐 서버 설정을 바로 시작하지 않게 한다(D890, 2.11.0 실측) - 격리와 상관없이 모든 Kimi 호출에 싣는다
KIMI_NO_WATCH = {"KIMI_CODE_WATCH": "0"}


def isolation_env(family: str | None, *, home: Path | None = None,
                  real: Path | None = None, instance: str | None = None,
                  empty_home: bool = False, env: dict[str, str] | None = None,
                  argv: list[str] | None = None) -> dict[str, str]:
    """벤더의 격리 홈을 환경에 적용한다. 어댑터는 호출 전용 홈을 준비해 넘길 수 있다.
    `argv` 는 Hermes 가 고른 프로필(`--profile`)을 읽는 데만 쓴다."""
    if env is None:
        env = clean_env()
    selected = {"real": real, "instance": instance} if real is not None else {}
    if family == "claude":
        env["CLAUDE_CONFIG_DIR"] = str(home or isolated_claude_config(**selected))
        # CLAUDE_CONFIG_DIR만으로는 ~/.claude/CLAUDE.md가 들어온다.
        env["HOME"] = str(isolated_claude_home())
        env.update(CLAUDE_ISOLATION_ENV)
    elif family == "codex":
        env["CODEX_HOME"] = str(home or isolated_codex_home(**selected))
    elif family == "kimi":
        # 계정을 고른 노드(D721)는 그 계정 폴더의 자격을 잇는다 - 빼먹으면 기본 계정으로 돈다
        env["KIMI_CODE_HOME"] = str(home or isolated_kimi_code_home(**selected))
        # 사람의 셸에 켜 둔 믿음이 격리한 노드까지 오지 않게 한다(D890). 설정의 같은 칸은 `PERSONAL_TOML_TABLES` 가 뺀다
        env.update(KIMI_NO_WATCH, KIMI_CODE_TRUST_WORKSPACE="0")
    elif family == "hermes":
        source = dict(env)
        env["HERMES_HOME"] = str(home or isolated_hermes_home(source, argv, instance=instance))
        env.update(HERMES_ISOLATION_ENV)
    elif family == "opencode":
        source = dict(env)
        for name in (*OPENCODE_CONFIG_ENV, OPENCODE_DB):
            env.pop(name, None)
        env.update(_opencode_xdg(home or isolated_opencode_home(source, instance=instance)))
        env.update(OPENCODE_ISOLATION_ENV)
        if (signed := _opencode_sign_in(source)) is not None:
            env[OPENCODE_DB] = str(signed)                  # 2.x 의 그 실행만의 서버에만 남는다 - `opencode_cli.launch` 가 판을 보고 정한다
    elif family == "grok":
        home = home or isolated_grok_home()
        for name in grok_settings.unwanted_env(env):        # 사람의 셸에 둔 설정이 격리를 뚫지 않게 아는 이름만 남긴다(D862)
            del env[name]
        env["GROK_HOME"] = str(home)
        set_shell_home(env, isolated_grok_shell_home())
        env.update({**_COMPAT_OFF, **grok_settings.ISOLATED_ENV})
        if not _grok_sandboxed(home, env):                  # 샌드박스는 함께 쓰는 폴더를 막는다 - 그때는 홈마다 제 것을 푼다
            env["GROK_AGENT_HOST_RUNTIME_DIR"] = str(isolated_grok_runtime())
        grok_env(env)
    elif family == "agy":
        set_shell_home(env, (home or isolated_antigravity_home()).resolve())
        agy_env(env)
    elif family == "dsh":
        # 설정과 로그인과 켜 둔 플러그인이 모두 이 폴더에 산다(D880). 사람의 것에서 잇는 것은 없다 - 키는 Nabla 의 중계가 쥔다. 부르는 쪽이 그 호출만의 새 폴더를 준다
        shell = isolated_empty_home("dsh").resolve()
        env["DSH_HOME"], env["DSH_AGENTS_HOME"] = str(home), str(shell / ".agents")
        set_shell_home(env, shell)
    if empty_home:
        # Kimi ACP는 --skills-dir를 읽지 않아 HOME 기준 탐색을 별도로 막는다.
        set_shell_home(env, isolated_empty_home(family or "acp"))
    return env


@contextmanager
def scratch_workspace(label: str = "cli"):
    """홈 트리 **밖** 일회용 CLI 작업 폴더 — D20 조상 CLAUDE.md 주입 차단 + 자동 정리.

    graph_runner 의 노드 스크래치와 동일한 원리. 오케스트레이터 라우팅·증류처럼
    엔진 밖에서 어댑터를 직접 호출하는 모든 경로는 이걸 써야 한다(감사 수정 D21).

    ⚠️ 뿌리를 `tempfile.gettempdir()` 에서 `hostpath.scratch_root()` 로 바꿨다.
    Windows 의 기본 임시 폴더가 `C:\\Users\\<나>\\AppData\\Local\\Temp` 로 **홈 안**이라
    그대로 쓰면 D20 이 되살아난다.
    """
    d = Path(hostpath.scratch_root()) / f"{label}-{uuid.uuid4().hex[:8]}"
    d.mkdir(parents=True, exist_ok=True)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _repo_root() -> Path:
    # adapters -> executor -> backend -> nabla
    return Path(__file__).resolve().parents[3]


_CLI_HOME_STAMPS: dict[str, tuple[int, int]] = {}
_CLI_HOME_LOCK = threading.Lock()


def cli_home_path() -> Path:
    """격리 홈 위치만 반환한다. 경로 검증에서 폴더를 만들거나 권한을 바꿀 필요는 없다."""
    return Path(os.environ.get("NABLA_CLI_HOME", _repo_root() / ".cli-home"))


def cli_home_root() -> Path:
    """기존 권한 수리는 루트마다 한 번만 한다. 비동기 호출부는 스레드에서 준비한다."""
    from backend.private_paths import private_directory

    root = cli_home_path()

    def identity() -> tuple[str, tuple[int, int] | None]:
        try:
            info = root.lstat()
        except FileNotFoundError:
            info = None
        if info is not None and (stat.S_ISLNK(info.st_mode) or
                                 getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise OSError("Private storage cannot be a link or junction")
        key = os.path.normcase(str(root.resolve()))
        stamp = (info.st_dev, info.st_ino) if info is not None else None
        return key, stamp

    key, stamp = identity()
    if stamp is not None and _CLI_HOME_STAMPS.get(key) == stamp:
        return root
    with _CLI_HOME_LOCK:
        # 쓰는 쪽만 직렬화한다. 이미 보호된 루트 조회는 다른 루트의 긴 수리를 기다리지 않는다.
        key, stamp = identity()
        if stamp is None or _CLI_HOME_STAMPS.get(key) != stamp:
            private_directory(root, allow_child_links=True)
            info = root.lstat()
            _CLI_HOME_STAMPS[key] = (info.st_dev, info.st_ino)
    return root


def _copy_if(src: Path, dst: Path) -> None:
    """실홈 → 격리 dir 크레덴셜 복사. 격리 dir 쪽이 더 최신이면 건드리지 않는다.

    무조건 덮어쓰면 격리 dir 안에서 refresh 된 토큰이 실홈의 만료 전 스냅샷으로
    클로버되어 장시간 실행(무제한 루프)에서 인증 실패가 반복된다(감사 수정).
    copy2 가 mtime 을 보존하므로 '>' 비교로 재복사 루프도 없다.
    """
    if not (src.exists() and src.is_file()):
        return
    try:
        if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
            return
    except OSError:
        pass
    _copy_over(src, dst)


def _beside(dst: Path) -> Path:
    """`dst` 옆의 임시 이름 — 다 만든 것을 한 번에 바꿔 넣는다. 한 폴더를 여러 호출이 함께 쓰므로(D853) 제자리에 쓰면 옆에서 켜지는 CLI 가 반쯤 쓴 로그인을 읽는다."""
    return dst.with_name(f"{dst.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")


def _copy_over(src: Path, dst: Path) -> None:
    tmp = _beside(dst)
    try:
        shutil.copy2(src, tmp)
        if os.name != "nt":
            tmp.chmod(0o600)  # 원본의 넓은 모드를 복사해도 자격 사본은 계정 전용으로 둔다.
        atomic_io.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _place_role(path: Path, context_md: str | None) -> None:
    """역할 글(CLAUDE.md · AGENTS.md)을 그 폴더에 둔다. 없으면 남은 것을 지운다 — 개인/이전 컨텍스트 잔재 제거(미주입 보장)."""
    if context_md:
        _put(path, context_md.encode("utf-8"))
    elif path.exists() or path.is_symlink():
        path.unlink(missing_ok=True)


def _skip_first_cleanup(d: Path) -> None:
    """새 Claude 설정 폴더에 "치웠다" 표지를 둔다(D853).

    Claude Code 는 옛 기록을 치운 때를 이 파일에 적는데, 표지가 없는 폴더에서는 켤 때마다 그 일을 다시 한다 — 치울 것이 없는 새 폴더인데 호출마다 CPU 3 ~ 10초였다
    (2026-12-25 실측, 2.1.355: 표지가 있으면 0.4 ~ 0.7초, 이틀 묵은 표지도 같다). 없을 때만 적는다. 있는 표지는 Claude Code 의 것이다.
    """
    mark = d / ".last-cleanup"
    if not mark.exists():
        atomic_io.write_text(mark, time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()))


# ── 벤더 설정(TOML) 정제 (D117) ─────────────────────────────────────────
# 격리 홈에 복사하는 벤더 `config.toml` 은 크레덴셜 위치·모델 목록만이 아니라 **사용자의 하네스**도 싣는다.
# 2026-09-25 이 기계: `~/.kimi-code/config.toml` 에 개인 훅 7개(`[[hooks]]`, 전부 orca 것)와 `[mcp.client]`,
# 개인 스킬 폴더(`extra_skill_dirs`·`merge_all_available_skills`)가 있었고, `~/.grok/config.toml` 에는 개인 MCP
# 서버(`[mcp_servers.fusion]`)가 있었다. 통째로 복사하면 격리 노드(kimi 는 auto, grok 은 bypassPermissions)에
# 그것이 그대로 붙는다 — D89 가 "MCP Servers (0)" 으로 막은 상태가 조용히 되돌아간다. 그래서 복사할 때 걷는다.
#: 표 이름(첫 키)이 이것이면 그 표(하위 표·배열 표 포함)를 통째로 뺀다. `workspace` 는 사람이 더한 폴더와, 프로젝트를 믿는지 묻지 말라는 칸이다(D890).
PERSONAL_TOML_TABLES = frozenset({"hooks", "mcp", "mcp_servers", "mcpServers", "workspace"})
#: 루트의 이 키(값이 여러 줄이어도)를 뺀다 — 인라인 표로 적힌 훅·MCP 와 kimi 의 개인 스킬 폴더.
PERSONAL_TOML_ROOT_KEYS = PERSONAL_TOML_TABLES | {"extra_skill_dirs", "merge_all_available_skills"}

_TOML_HEADER = re.compile(r"^\s*\[\[?\s*(?P<name>[^\[\]#]+?)\s*\]\]?\s*(?:#.*)?$")
_TOML_KEY = re.compile(r"""^\s*(?P<key>"(?:[^"\\]|\\.)*"|'[^']*'|[A-Za-z0-9_-]+)\s*[.=]""")


def _first_key(name: str) -> str:
    """점 표기 키의 첫 조각(따옴표를 벗긴 것). `"mcp_servers" . x` → `mcp_servers`."""
    s = name.strip()
    if s[:1] == '"':
        m = re.match(r'"((?:[^"\\]|\\.)*)"', s)
        return m.group(1) if m else s
    if s[:1] == "'":
        end = s.find("'", 1)
        return s[1:end] if end > 0 else s
    return s.split(".", 1)[0].strip()


def _toml_scan(line: str, depth: int, ml: Optional[str]) -> tuple[int, Optional[str]]:
    """한 줄을 지나며 괄호 깊이와 여러 줄 문자열 상태를 갱신한다 — 문자열·주석 안의 괄호는 안 센다.

    TOML 전체 파서가 아니다. 여기서 필요한 것은 "지금 줄이 표 머리인가, 값의 이어짐인가" 뿐이고, 결과는
    마지막에 `tomllib` 로 다시 검증한다(틀리면 정제 실패 = 복사하지 않음).
    """
    i, n = 0, len(line)
    while i < n:
        if ml is not None:
            j = line.find(ml, i)
            if j < 0:
                return depth, ml
            i, ml = j + 3, None
            continue
        c = line[i]
        if c == "#":
            break
        if line.startswith('"""', i) or line.startswith("'''", i):
            ml, i = line[i:i + 3], i + 3
            continue
        if c == '"':
            i += 1
            while i < n and line[i] != '"':
                i += 2 if line[i] == "\\" else 1
            i += 1
            continue
        if c == "'":
            j = line.find("'", i + 1)
            i = j + 1 if j >= 0 else n
            continue
        if c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
        i += 1
    return depth, ml


def sanitize_vendor_toml(text: str, *, drop_tables: frozenset = PERSONAL_TOML_TABLES,
                         drop_root_keys: frozenset = PERSONAL_TOML_ROOT_KEYS) -> Optional[str]:
    """벤더 `config.toml` 에서 개인 하네스(훅·MCP·개인 스킬 폴더)를 걷은 텍스트. 증명 못 하면 None.

    나머지 줄은 **원문 그대로** 둔다(주석·순서·따옴표 보존 — 다시 직렬화하지 않는다). 원문이나 결과가
    `tomllib` 로 읽히지 않거나 뺄 키가 루트에 남아 있으면 None 이다 — 호출측은 그때 설정을 **복사하지
    않는다**(fail closed). 읽히지 않는 원문은 줄 단위 판단의 근거가 없다.
    """
    try:
        tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return None
    out: list[str] = []
    at_root, skip_table, skip_value = True, False, False
    depth, ml = 0, None
    for line in text.splitlines(keepends=True):
        if depth == 0 and ml is None and not skip_value:
            m = _TOML_HEADER.match(line)
            if m:
                at_root = False
                skip_table = _first_key(m.group("name")) in drop_tables
                if not skip_table:
                    out.append(line)
                continue
            if at_root:
                km = _TOML_KEY.match(line)
                if km and _first_key(km.group("key")) in drop_root_keys:
                    depth, ml = _toml_scan(line, 0, None)
                    skip_value = depth > 0 or ml is not None
                    if not skip_value:
                        depth = 0
                    continue
        depth, ml = _toml_scan(line, depth, ml)
        if skip_value:
            if depth <= 0 and ml is None:
                skip_value, depth = False, 0
            continue
        if not skip_table:
            out.append(line)
    if skip_value or depth != 0 or ml is not None:
        return None
    clean = "".join(out)
    try:
        parsed = tomllib.loads(clean)
    except (tomllib.TOMLDecodeError, ValueError):
        return None
    if any(k in parsed for k in drop_tables | drop_root_keys):
        return None
    return clean


# Kimi Code 모델 표(2026-12-29)와 CLI 2.11.1 설정. -p 와 ACP 는 로그인 때 받은 목록을 갱신하지 않는다.
# https://www.kimi.com/code/docs/en/kimi-code/models.html
_KIMI_FLASH_TOML = """
[models."kimi-code/k3.2-flash"]
provider = "managed:kimi-code"
model = "k3.2-flash"
max_context_size = 1048576
capabilities = ["thinking", "always_thinking", "image_in", "video_in", "tool_use"]
support_efforts = ["low", "high", "max"]
default_effort = "high"
"""


def _with_kimi_flash(clean: str) -> str:
    """구독 계정의 정제본에 빠진 별칭만 보충한다. 사용자가 정한 모델과 기본값은 그대로 둔다."""
    config = tomllib.loads(clean)
    providers, models = config.get("providers"), config.get("models", {})
    if not isinstance(providers, dict) or not isinstance(providers.get("managed:kimi-code"), dict):
        return clean
    alias, = tomllib.loads(_KIMI_FLASH_TOML)["models"]
    if not isinstance(models, dict) or alias in models:
        return clean
    candidate = clean + _KIMI_FLASH_TOML
    try:
        tomllib.loads(candidate)
    except ValueError:  # 인라인 표 등은 뒤에 항목을 더할 수 없다
        return clean
    return candidate


def copy_vendor_config(src: Path, dst: Path, *, drop_tables: frozenset = PERSONAL_TOML_TABLES,
                       drop_root_keys: frozenset = PERSONAL_TOML_ROOT_KEYS, kimi_home: bool = False) -> bool:
    """실홈 벤더 설정 → 격리 사본(정제본). 정제본을 썼거나 이미 같으면 True, 못 쓰면 False.

    `_copy_if` 와 달리 **mtime 으로 건너뛰지 않는다** — 격리 쪽 사본이 더 새것이어도 정제 전의 옛 사본일 수
    있다(2026-09-25 이 기계의 `.cli-home/kimi-code-home/config.toml` 이 훅을 든 채였다). 설정은 크레덴셜이
    아니라 격리 안에서 갱신될 값이 없으니 매번 원본에서 다시 만든다. 원본이 없으면 남은 사본만 정제한다.
    정제를 증명 못 하면 사본을 **지운다** — 개인 훅이 도는 것보다 설정 없이 도는 쪽이 낫다. Grok 은 이 길을 쓰지 않는다 - 그 파일에는 사람이 건 제한도
    있어, 못 옮기면 시작하지 않는다(`grok_settings`, D862).
    """
    source = src if src.is_file() else (dst if dst.is_file() else None)
    if source is None:
        return False
    try:
        text = atomic_io.read_bytes(source).decode("utf-8") if kimi_home else source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = None
    clean = sanitize_vendor_toml(text, drop_tables=drop_tables, drop_root_keys=drop_root_keys) if text is not None else None
    try:
        if clean is None:
            dst.unlink(missing_ok=True)
            return False
        if kimi_home:
            # ACP 가 함께 읽는 홈이다. 원본이 없으면 남은 사본만 정제하고, 최종본을 한 번에 교체한다.
            if source == src:
                clean = _with_kimi_flash(clean)
            _put(dst, clean.encode("utf-8"))
            return True
        if dst.is_file() and dst.read_text(encoding="utf-8") == clean:
            return True
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(clean, encoding="utf-8", newline="")
        return True
    except (OSError, UnicodeDecodeError):
        # 정제본을 못 썼다 — 옛(미정제) 사본이 남아 있지 않게 한 번 더 지워 본다
        try:
            dst.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def _share_file(real: Path, dst: Path, *, write_back: bool = True) -> None:
    """회전하는 **단일 파일** 크레덴셜을 실홈과 공유한다(codex `auth.json`).

    `_link_dir` 와 같은 문제, 다른 모양이다. kimi 는 크레덴셜이 디렉터리라 디렉터리째 링크하면
    끝이지만 codex 는 `CODEX_HOME/auth.json` 파일 하나다. 복사하면 노드 안에서 갱신된 토큰이
    그 사본에만 남고, 실홈은 **이미 소비된 refresh_token 을 든 옛 파일**로 남는다. 그러면
    다음 노드가 그 옛 파일을 복사해 와서 갱신을 시도하다 즉사한다.

    2026-08-06 실측(run_ca6eb5b42c78): `~/.codex/auth.json` 은 7/24 자인데 격리 사본
    `codex-verifier/auth.json` 은 8/5 자였다 — 갱신분이 노드 사본에 갇힌 증거다. ∇ 의 설계
    검증 노드가 `Your access token could not be refreshed because your refresh token was
    already used` 로 죽었다(설계 7분을 태운 뒤였다).

    두 단계로 자가 치유한다:
      1. dst 가 **실파일**이고 실홈보다 새것이면 → 실홈으로 되쓴다(사본에 갇힌 갱신분 회수).
         CLI 가 temp+rename 으로 쓰면 심볼릭 링크가 실파일로 바뀌는데, 그 경우가 여기다.
      2. dst 를 실홈을 가리키는 심볼릭 링크로 (다시) 만든다 → 그 뒤의 in-place 갱신은 모두가 공유. 링크도 사본도 한 번에 바꿔 넣는다 — 그 폴더로 이미 도는
         호출이 있어(D853) 지우고 새로 만들면 그 사이에 켜진 CLI 가 로그인이 없다고 본다.
    `shutil.rmtree` 는 링크를 따라가지 않으므로(kimi 에서 실측) 격리 dir 정리가 실홈을 지우지 않는다.
    실패해도 예외를 올리지 않는다 — 크레덴셜 배치가 실행을 막으면 안 되고, 최악이라도 복사 동작으로 떨어진다.

    `write_back=False` 면 1단계를 건너뛴다(사본은 버린다). 회전하지 않는 파일(Hermes `.env`)이 쓴다 - 사람의 파일을 고쳐 쓸 까닭이 없다(D721).
    """
    tmp = _beside(dst)
    try:
        if dst.is_symlink():
            if dst.resolve() == real.resolve():
                return                                   # 이미 공유 중
        elif dst.is_file():
            newer = write_back and (not real.exists() or dst.stat().st_mtime > real.stat().st_mtime)
            if newer:
                real.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, real)
                # 크레덴셜 권한 유지. ⚠️ Windows 에서는 읽기전용 비트만 건드리는 사실상
                # no-op 이다(권한 모델이 ACL). 예외도 안 나므로 **의도한 방어가 안 걸린
                # 채로 조용히 지나간다.** 단일 사용자 프로필은 이미 사용자 전용 ACL 이라
                # 실질 위험은 낮지만, 공유 머신으로 옮기면 여기가 구멍이다.
                os.chmod(real, 0o600)
        if not real.exists():
            dst.unlink(missing_ok=True)
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp.symlink_to(real)
        atomic_io.replace(tmp, dst)
    except OSError:                                       # 링크를 걸 수 없는 파일시스템 · 권한 없는 Windows — 사본을 둔다
        if write_back and not dst.is_symlink():
            _copy_if(real, dst)
        elif real.is_file():                              # 딴 데를 가리키는 링크, 되쓰지 않는 파일의 옛 사본 — 언제나 지금 것으로
            _copy_over(real, dst)
    finally:
        tmp.unlink(missing_ok=True)


def home_name(node_spec: dict, context_md: str | None) -> str | None:
    """이 호출의 격리 폴더가 누구의 것인가 — 보통은 노드다. 스웜의 조각은 맡은 일꾼과 그 역할 글의 것이다(`_home`, D853).

    조각마다 새로 만들면 벤더가 풀어 두는 파일과 로그인 사본이 조각 수만큼 쌓이고, 로그인이 사본마다 따로 갱신된다(갱신 토큰은 한 번만 쓴다 — `_share_file`).
    역할 글의 지문을 넣어 역할이 다르면 폴더도 다르다 — 나란히 도는 둘이 서로의 CLAUDE.md 를 바꾸지 않는다. 지문이 앞인 까닭은 `_safe_instance` 가 뒤를 자르기 때문이다.
    """
    worker = (node_spec or {}).get("_home")
    if not worker:
        return (node_spec or {}).get("id")
    return hashlib.sha256((context_md or "").encode("utf-8")).hexdigest()[:12] + "-" + str(worker)


def _safe_instance(instance: str | None) -> str:
    """노드 id → 디렉토리 접미사(경로 문자 제거)."""
    if not instance:
        return ""
    return "-" + "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in instance)[:40]


#: 격리된 Claude 의 설정 — 개인 hooks · statusline 이 없고, 다른 Claude 세션과 말을 주고받지 않는다(D853). 같은 설정 폴더로 도는 세션은 서로 보이고(`ListAgents`),
#: 권한을 묻지 않는 둘 사이의 말은 그대로 배달된다 — 옆 일꾼의 글이 이 일꾼의 요청에 들어왔다(2026-12-25 실측, 2.1.355). macOS · Linux 는 폴더가 달라도 보일 수 있다.
#: `SendMessage` 는 남긴다 — 자기 하위 에이전트를 잇는 도구이기도 하고, 받는 쪽이 거절한다.
_CLAUDE_SETTINGS = b'{"crossSessionInbound": "refuse", "permissions": {"deny": ["ListAgents"]}}\n'


def isolated_claude_config(real: Path | None = None, *, instance: str | None = None,
                           context_md: str | None = None) -> Path:
    """instance 를 주면 노드별 별도 dir(병렬 노드의 CLAUDE.md 경합 방지). context_md 를
    주면 격리 dir 의 CLAUDE.md 로 기록 — CLI 가 네이티브 유저 메모리 경로로 읽는다.

    ⚠️ CLAUDE_CONFIG_DIR 만으로는 부족하다(2026-07-07 실측): 최신 claude CLI 가 사용자
    메모리(~/.claude/CLAUDE.md)를 홈 기준으로도 읽어 개인 컨텍스트가 주입됐다.
    → 어댑터는 이 dir 과 함께 isolated_claude_home() 을 HOME 으로 지정해야 한다.
    """
    real = real or Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    d = cli_home_root() / f"claude{_safe_instance(instance)}"
    d.mkdir(parents=True, exist_ok=True)
    for f in (".credentials.json", ".claude.json"):
        _copy_if(real / f, d / f)
    _put(d / "settings.json", _CLAUDE_SETTINGS)
    _skip_first_cleanup(d)
    _place_role(d / "CLAUDE.md", context_md)
    return d


def endpoint_claude_config(base: Path, *, instance: str | None = None, context_md: str | None = None) -> Path:
    """비-네이티브 끝점 행(Claude Code 를 다른 벤더의 API 에 향하게 한 행)의 격리 설정 dir — **로그인이 없다**.

    `isolated_claude_config` 와 달리 어떤 크레덴셜 파일(`.credentials.json` · `.claude.json`)도 읽거나 복사하지 않는다 — 이 호출은
    구독이 아니라 끝점의 API 키(환경변수)로 돌고, 구독의 로그인은 구독의 폴더에만 있다. `base` 는 사용자 소유 폴더
    (`model_catalog.config_dir_for`)이고 instance 를 주면 그 아래 노드별 폴더를 쓴다(병렬 노드의 CLAUDE.md 경합 방지)."""
    d = base / f"node{_safe_instance(instance)}" if instance else base
    d.mkdir(parents=True, exist_ok=True)
    _put(d / "settings.json", _CLAUDE_SETTINGS)
    _skip_first_cleanup(d)
    _place_role(d / "CLAUDE.md", context_md)
    return d


def isolated_claude_home() -> Path:
    """claude 호출용 격리 HOME — ~/.claude/CLAUDE.md 홈 기준 주입 차단(누수 실측 후 추가)."""
    home = cli_home_root() / "claude-home"
    (home / ".claude").mkdir(parents=True, exist_ok=True)
    stale = home / ".claude" / "CLAUDE.md"
    if stale.exists() or stale.is_symlink():
        stale.unlink()
    return home


def isolated_codex_home(real: Path | None = None, *, instance: str | None = None,
                        context_md: str | None = None) -> Path:
    real = real or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    d = cli_home_root() / f"codex{_safe_instance(instance)}"
    d.mkdir(parents=True, exist_ok=True)
    # codex 가 CODEX_HOME/.tmp 에 플러그인 repo clone 등 수십 MB 를 쌓음(실측 87MB) —
    # '크레덴셜만 복사' 원칙에 맞게 임시 산출물은 진입 시 정리(감사 수정)
    shutil.rmtree(d / ".tmp", ignore_errors=True)
    # auth.json 은 **회전하는 공유 상태**라 복사하면 안 된다 — kimi 와 같은 사고가 codex 에서
    # 재현됐다(2026-08-06, run_ca6eb5b42c78: `refresh token was already used`).
    _share_file(real / "auth.json", d / "auth.json")
    for f in ("version.json", "models_cache.json"):
        _copy_if(real / f, d / f)
    _place_role(d / "AGENTS.md", context_md)
    return d


def isolated_codex_skill_config(real_home: Path | None = None) -> str:
    """실홈 스킬을 읽지 않고 경로별 비활성화 설정만 조립한다.

    Windows CLI는 CODEX_HOME/HOME/USERPROFILE을 바꿔도 OS 실홈의
    .agents/skills를 발견한다. 공식 skills.config 설정은 이 소스도 차단한다.
    내장 스킬은 격리 CODEX_HOME 안에 있으므로 이 목록에 포함하지 않는다.
    """
    root = (real_home or Path.home()) / ".agents" / "skills"
    paths = set(root.rglob("SKILL.md"))
    # 직접 연결한 스킬 디렉터리도 포함한다(Path.rglob는 symlink를 따라가지 않는다).
    paths.update(root.glob("*/SKILL.md"))
    entries = ["{path=" + json.dumps(path.as_posix(), ensure_ascii=False) + ",enabled=false}"
               for path in sorted(paths) if path.is_file()]
    return "skills.config=[" + ",".join(entries) + "]"


def _link_dir(src: Path, dst: Path) -> None:
    """**공유돼야 하는 가변 상태**(OAuth 크레덴셜)는 복사하지 말고 실홈을 가리키게 한다.

    복사하면 회전(rotation)이 사본들을 갈라놓는다. kimi 액세스 토큰 수명은 900초라,
    노드 하나가 오래 돌면 그 안에서 토큰이 여러 번 갱신되는데 사본에 쓴 갱신분은
    다른 노드에 닿지 않는다. 2026-08-05 실측 사고: coder 가 65분 도는 동안 갱신된 토큰이
    자기 사본에만 남아, 다음 노드(code_verifier)가 **이미 소비된 refresh_token 을 든 옛 사본**
    으로 갱신을 시도하다 1초 만에 `auth.login_required` 로 죽었다(런 전체 실패).

    링크는 **디렉터리** 단위로 건다 — CLI 가 토큰 파일을 통째로 갈아끼워도(temp+rename)
    링크가 살아남는다. `shutil.rmtree` 는 심볼릭 링크를 따라 들어가지 않으므로(실측 확인)
    호출 dir 정리가 실홈 크레덴셜을 지우지 않는다.

    Windows 에서 심볼릭 링크 권한이 없으면(개발자 모드 꺼짐·비관리자 — WinError 1314) **junction** 으로
    건다(A-21). junction 은 권한이 필요 없고, Python 3.12 의 `shutil.rmtree` 는 junction 도 따라 들어가지
    않는다(2026-09-25 실측: 부모를 지워도 대상 파일이 남고, junction 자체는 `unlink` 로 링크만 지워진다).
    복사로 떨어지지 않는다 — 복사는 위의 토큰 회전 사고 그 자체다.
    """
    if not (src.exists() and src.is_dir()):
        return
    if _is_dir_link(dst):
        try:
            if dst.readlink() == src or dst.resolve() == src.resolve():
                return
        except OSError:
            pass
        dst.unlink()                      # 링크 자체만 지운다 — 대상은 그대로
    elif dst.exists():
        shutil.rmtree(dst, ignore_errors=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        dst.symlink_to(src, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi

        _winapi.CreateJunction(str(src.resolve()), str(dst))   # 대상은 절대 경로여야 한다


def _is_dir_link(p: Path) -> bool:
    """심볼릭 링크이거나 junction(Windows) — 따라 들어가지 말고 링크 자체만 다뤄야 하는 자리."""
    try:
        return p.is_symlink() or bool(getattr(p, "is_junction", lambda: False)())
    except OSError:
        return False


def _copy_dir_if(src: Path, dst: Path) -> None:
    """디렉토리 내 파일들을 mtime 기준으로 격리 dir 에 복사(_copy_if 를 파일별 적용)."""
    if not (src.exists() and src.is_dir()):
        return
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        if f.is_file():
            _copy_if(f, dst / f.name)


def isolated_kimi_code_home(real: Path | None = None, *, instance: str | None = None) -> Path:
    """kimi(신형 standalone Kimi Code CLI) 격리 홈 — KIMI_CODE_HOME 으로 지정한다.

    크레덴셜은 연결하고 정제한 설정만 복사한다. 개인
    sessions/user-history/skills 는 두지 않아 개인 대화·지시가 실험 노드에 새지 않게 한다
    (claude 격리와 동일 원리). 노드 role(context_md)은 어댑터가 프롬프트 프리앰블로
    주입한다(kimi 는 print 모드에서 system 채널이 없음). instance 를 주면 병렬 노드별 별도 dir.
    """
    real = real or Path(os.environ.get("KIMI_CODE_HOME") or Path.home() / ".kimi-code")
    d = cli_home_root() / f"kimi-code-home{_safe_instance(instance)}"
    d.mkdir(parents=True, exist_ok=True)
    _copy_if(real / "device_id", d / "device_id")
    # 설정은 정제본으로 — 개인 훅·MCP·개인 스킬 폴더를 걷는다(D117, copy_vendor_config)
    copy_vendor_config(real / "config.toml", d / "config.toml", kimi_home=True)
    # 크레덴셜·oauth 는 **복사가 아니라 링크** — 토큰 회전이 노드 사본들을 갈라놓는다(_link_dir).
    # 격리 목적(개인 sessions·user-history·skills 차단)은 그대로다. 크레덴셜은 어차피
    # 복사하고 있었으므로 링크로 바꾼다고 새로 새는 것은 없다.
    _link_dir(real / "credentials", d / "credentials")
    _link_dir(real / "oauth", d / "oauth")
    return d


#: Grok 이 자기 홈(`GROK_HOME`)에서 지시 · 도구 · 허락으로 읽는 이름(공식 문서의 `~/.grok/…`, 2026-12-25). 우리는 하나도 두지 않으므로 있으면 앞서 돈 노드가 만든 것이다 -
#: 지우지 못하면 시작하지 않는다. 소문자로 맞댄다(Windows 와 macOS 는 이름의 대소문자를 가리지 않는다).
_GROK_HOME_CONTEXT = frozenset("""
    agents.md agent.md claude.md claude.local.md rules skills commands agents personas roles workflows bundles memory memory-v2 hooks hooks-paths hooks.json plugins
    installed-plugins extensions mcp.json .mcp.json lsp.json mcp_credentials.json trusted_folders.toml settings.json
""".split())
#: 그 홈에 남겨 두는 이름 - 우리가 옮겨 둔 것과, 도는 CLI 가 적는 상태(이어 하기 · 실행 환경 · 기록). 여기 없는 이름은 시작할 때마다 지운다(D862, 세 판의 홈에서 재었다)
_GROK_HOME_STATE = frozenset("""
    config.toml sandbox.toml requirements.toml managed_config.toml managed_config.sig.json managed_config.expired.sig.json team_hooks.json team_hooks.sig.json
    auth.json auth-xai-subscription-token.json models_cache.json agent_id .metadata_version version.json
    sessions agent-host daemon runtime bin bundled vendor cursor-worker-ts docs README.md logs debug crash memtrace downloads worktrees worktree_pool workspaces
    active_sessions.json active_sessions.json.corrupt experiments_state.json experiments_remote.json
""".split())
#: 이름을 몰라도 상태인 것 - 데이터베이스와 그 곁 파일, 잠금, 기록, 쓰는 중인 임시 파일. 도는 CLI 가 쥐고 있고 지시로 읽히는 꼴이 아니다
_STATE_FILE = re.compile(r".+\.(?:db|sqlite3?|lock|log|jsonl|pid|sock)(?:-\w+)?|.*\.tmp.*")
#: 셸 홈(`HOME`)에서 읽는 이름. `.agents`(스킬 · 명령)는 `_COMPAT_OFF` 에 끄는 칸이 없다 - 심어 보니 그대로 읽었다(2026-12-25 실측, 1.0.116 · 2.0.25)
_SHELL_HOME_CONTEXT = (".claude", ".claude.json", ".agents", ".cursor", ".codex", ".grok", "AGENTS.md", "CLAUDE.md")


_LONG = "\\\\?\\"


def _long(path: Path) -> Path:
    """Windows 의 260자를 넘는 자리까지 닿는 경로. Grok 의 세션 폴더는 작업 폴더의 경로 전체를 이름으로 쓴다."""
    text = os.path.abspath(path)
    return Path(_LONG + text) if sys.platform == "win32" and not text.startswith("\\\\") else Path(text)


def erase(path: Path) -> bool:
    """파일이나 폴더 하나를 지운다. 링크는 링크만 지우고, 읽기 전용 표시는 벗긴다(Windows 는 그런 파일을 지우지 못한다). 남은 것이 없거나 빈 폴더뿐이면 True."""
    def again(function: Callable[..., Any], name: str, _: object) -> None:
        os.chmod(name, stat.S_IRWXU)
        function(name)

    path = _long(path)
    try:
        if _is_dir_link(path) or not path.is_dir():
            if path.is_file() and not path.is_symlink():
                path.chmod(stat.S_IRUSR | stat.S_IWUSR)
            atomic_io.unlink(path, missing_ok=True)
        else:
            shutil.rmtree(path, **{"onexc" if sys.version_info >= (3, 12) else "onerror": again})
    except OSError:
        pass
    try:
        return not os.path.lexists(path) or (path.is_dir() and not _is_dir_link(path) and not any(path.iterdir()))
    except OSError:
        return False                                        # 들여다보지 못한다


def _grok_folder(name: str) -> Path:
    """격리 홈 하나의 자리. 링크면 시작하지 않는다 - 따라 들어가면 사람의 폴더를 치우고 그 설정을 덮어쓴다."""
    folder = cli_home_root() / name
    if _is_dir_link(folder):
        raise grok_settings.Unreadable(f"Grok Build was not started: {folder} is a link to another folder. Remove the link and try again.")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _drop_leftovers(entries: Iterable[Path]) -> None:
    """앞서 돈 노드가 남긴 것을 지운다 - 우리가 만든 폴더라도 노드가 파일을 만들어 두면 다음 노드부터 그것이 지시나 허락이 된다. 지우지 못하면 시작하지 않는다."""
    for entry in entries:
        if not erase(entry):
            raise grok_settings.Unreadable(f"Grok Build was not started: {str(entry).removeprefix(_LONG)} was left by an earlier run and could not be removed."
                                           " Delete it and try again.")


def _saved_approvals(sessions: Path) -> list[Path]:
    """사람이 "늘 허락" 을 누른 기록(`sessions/<폴더>/permission*.toml`). 우리는 누르지 않으므로 있으면 노드가 적은 것이고, 다음 노드가 묻지 않고 명령을 돌린다(실측, 1.x)."""
    out: list[Path] = []
    try:
        folders = list(os.scandir(_long(sessions)))
    except FileNotFoundError:
        return out
    for folder in folders:
        if _is_dir_link(Path(folder.path)):
            out.append(Path(folder.path))
        elif folder.is_dir():
            try:
                out += [Path(entry.path) for entry in os.scandir(folder) if re.fullmatch(r"permission.*\.toml", entry.name, re.IGNORECASE)]
            except FileNotFoundError:
                continue                                    # 같은 홈을 쓰는 다른 노드가 방금 치웠다
    return out


def _clean_grok_home(home: Path) -> None:
    found = [entry for entry in home.iterdir()
             if _is_dir_link(entry) or (entry.name not in _GROK_HOME_STATE and not _STATE_FILE.fullmatch(entry.name))]
    known = [entry for entry in found if _is_dir_link(entry) or entry.name.lower() in _GROK_HOME_CONTEXT]
    _drop_leftovers(known)
    for entry in found:
        if entry not in known:
            erase(entry)                                    # 모르는 이름 - 새 판의 상태일 수도 있어, 도는 CLI 가 쥐고 있어 못 지우면 둔다
    _drop_leftovers(_saved_approvals(home / "sessions"))


def _bytes(path: Path) -> Optional[bytes]:
    """파일의 내용. 없으면 None, 있는데 못 읽으면 시작하지 않는다."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise grok_settings.Unreadable(f"Grok Build was not started: Nabla can't read its {path.name} ({error.strerror or type(error).__name__}), and limits in it would be lost.") from error


def _put(path: Path, data: Optional[bytes]) -> None:
    """격리 홈의 파일 하나를 이 내용으로 둔다(None 이면 없앤다). 같으면 건드리지 않고, 갈 때는 한 번에 간다 - 같은 홈을 쓰는 다른 노드가 그 사이에 뜬다."""
    if data is None:
        _drop_leftovers([path])
    elif path.is_symlink() or not path.is_file() or atomic_io.read_bytes(path) != data:
        atomic_io.write_bytes(path, data, mode=0o600)


#: 회사가 내려보낸 정책 둘과 그 서명. 셋의 글자가 그대로여야 CLI 가 회사의 것으로 친다 - 고친 사본은 사람의 것이 되어 못이 빠진다(공식 설명)
_GROK_POLICY, _GROK_POLICY_SIGN = ("requirements.toml", "managed_config.toml"), "managed_config.sig.json"


def _carry_grok_policy(real: Path, home: Path) -> None:
    """회사의 정책을 격리 홈에 둔다(D862). 줄일 것이 없으면 서명째 그대로 옮기고, 서명이 없으면 사람이 적은 설정과 같이 줄인다.
    서명한 정책에 우리가 옮기지 못하는 것이 있으면 시작하지 않는다. 사람의 홈에 정책이 없으면 이 격리 홈의 CLI 가 스스로 받아 둔 것만, 고친 데가 없을 때 남긴다."""
    names = (*_GROK_POLICY, _GROK_POLICY_SIGN)
    source = real if any((real / name).exists() for name in names) else home
    found = {name: data for name in names if (data := _bytes(source / name)) is not None}
    try:
        kept = {name: grok_settings.carry(source / name, found[name], grok_settings.policy) for name in _GROK_POLICY if name in found}
    except grok_settings.Unreadable:
        if source is real:
            raise
        kept = {}
    signed, whole = _GROK_POLICY_SIGN in found, all(kept.get(name) == found[name] for name in _GROK_POLICY if name in found)
    if signed and whole:
        kept[_GROK_POLICY_SIGN] = found[_GROK_POLICY_SIGN]
    elif source is home:
        kept = {}
    elif signed:
        raise grok_settings.Unreadable("Grok Build was not started: Nabla can't carry all of your organization's Grok Build policy into an isolated run.")
    for name in names:
        _put(home / name, kept.get(name))


def person_grok_home() -> Path:
    """사람의 Grok 이 쓰는 홈 - 셸의 `GROK_HOME` 이거나 `~/.grok`."""
    return Path(os.environ.get("GROK_HOME") or Path.home() / ".grok")


def isolated_grok_home(real: Path | None = None, *, instance: str | None = None) -> Path:
    """grok 격리 홈 — GROK_HOME 으로 지정(auth·config·models_cache 를 여기서 읽음).

    OAuth 크레덴셜과 줄인 config(`grok_settings`)·모델 캐시만 옮기고 개인 sessions/skills/memory/rules 는
    두지 않는다(개인 룰·대화 미주입). instance 를 주면 병렬 노드별 별도 dir.
    로그인은 1.x 와 2.x 가 같은 `auth.json` 에 서로 다른 이름으로 적는다(2026-12-25 실측) - 파일째 복사하므로 둘 다 따라온다.
    사람이 로그아웃하면 사본도 지운다. 사람의 설정에서 제한을 다 옮기지 못하면 `grok_settings.Unreadable` 이다(D862).

    ⚠️ 이것만으로는 부족하다 — grok 은 **벤더 호환 계층**으로 `~/.claude/*` 를 HOME 기준으로
    따로 찾는다. 반드시 `isolated_grok_shell_home()` 을 HOME 으로 함께 지정할 것(D89).
    """
    real = real or person_grok_home()
    home = _grok_folder(f"grok-home{_safe_instance(instance)}")
    _clean_grok_home(home)
    for name, rule in (("config.toml", grok_settings.config), ("sandbox.toml", grok_settings.sandbox)):
        data = _bytes(real / name)
        _put(home / name, grok_settings.carry(real / name, data, rule) if data is not None else None)
    _carry_grok_policy(real, home)
    for name in ("team_hooks.json", "team_hooks.sig.json"):         # 회사의 훅 - 서명이 맞지 않으면 CLI 가 읽지 않고 지운다(2026-12-25 실측, 1.0.116 · 2.0.25)
        _put(home / name, _bytes(real / name))
    for f in ("auth.json", "auth-xai-subscription-token.json"):
        if (real / f).is_file():
            _copy_if(real / f, home / f)
        else:
            _put(home / f, None)
    for f in ("models_cache.json", "agent_id", ".metadata_version", "version.json"):
        _copy_if(real / f, home / f)
    return home


def _grok_sandboxed(home: Path, env: dict[str, str]) -> bool:
    """이 Grok 이 샌드박스 안에서 도는가(Linux · macOS, 처음 값은 꺼짐). `strict` 는 작업 폴더와 `GROK_HOME` 밖을 읽지 못한다(공식 build/features/sandbox, 2026-12-25)."""
    if env.get("GROK_SANDBOX"):
        return True
    for path in (home / "config.toml", *(folder / name for folder in (home, Path("/etc/grok")) for name in _GROK_POLICY)):
        try:
            table = tomllib.loads(path.read_text(encoding="utf-8-sig")).get("sandbox")
        except (OSError, ValueError):
            continue
        if isinstance(table, dict) and table.get("profile", "off") != "off":
            return True
    return False


#: npm 꾸러미 `@xai-official/grok` 의 실행기(Node 스크립트) - 셸이 부르는 `grok` 이 이것이면 판은 `GROK_HOME/bin` 이 정한다
_GROK_NPM_LAUNCHER = "/@xai-official/grok/bin/grok"


def _is_grok_npm_launcher(found: str) -> bool:
    if sys.platform == "win32":
        script = (_winexec.unwrap([found]) or ["", ""])[1:2]
        return bool(script) and script[0].replace("\\", "/").lower().endswith(_GROK_NPM_LAUNCHER)
    return os.path.realpath(found).endswith(_GROK_NPM_LAUNCHER)


def grok_binary(command: str) -> str:
    """격리 홈으로 띄울 때 부를 grok - 사람이 터미널에서 `grok` 을 치면 도는 바로 그 판(D862).

    npm 의 실행기는 `GROK_HOME/bin` 의 실행 파일을 부르고, 없으면 자기 꾸러미의 것을 거기에 푼다. 격리는 `GROK_HOME` 을 바꾸므로 실행기를 그대로 부르면 노드는 격리 홈에
    처음 풀린 판에 묶인다 - 사람이 `grok update` 로 2.x 에 올려도 노드는 1.0.116 으로 돌았다(2026-12-25 실측, Windows · 꾸러미 1.0.116). 권한 플래그를 듣는지가 판마다 달라
    사람이 본 판과 노드의 판이 달라서는 안 된다. 그래서 실행기가 걸렸고 사람의 홈에 실행 파일이 있으면 그것을 곧장 부른다.
    실행 파일이 바로 걸리거나(공식 설치 스크립트 · 유닉스의 npm) 사람이 다른 명령을 적었으면 받은 그대로다."""
    found = shutil.which(command)
    if not found or not _is_grok_npm_launcher(found):
        return command
    binary = person_grok_home() / "bin" / ("grok.exe" if sys.platform == "win32" else "grok")
    return str(binary) if binary.is_file() else command


#: 실행 환경 폴더의 이름(판마다 하나)과, 마지막으로 쓴 뒤 두는 시간
_GROK_RUNTIME = re.compile(r"[0-9a-f]{64}")
_GROK_RUNTIME_KEEP_S = 14 * 86400
_DROPPED = ".nabla-dropped-"


def _prune_grok_runtimes(folder: Path) -> None:
    """오래 안 쓴 옛 판의 실행 환경을 지운다 - 2.x 는 스스로 치우지 않고(2026-12-25 실측 2.0.25) 하나가 401MB 다.

    쓴 때는 CLI 가 돌 때마다 고치는 `.lock-<이름>` 의 시각이다. 마지막에 쓴 판은 언제 썼든 남긴다. 이름을 바꾼 뒤에 지운다 - 도는 판은 Windows 가 그 자리에서 거절하고,
    반쯤 지운 폴더가 다 풀렸다는 표시(`.unpacked`)를 단 채 남지 않는다."""
    used: dict[str, float] = {}
    for entry in list(folder.iterdir()):
        if entry.name.startswith(_DROPPED):                 # 앞서 지우다 만 것
            shutil.rmtree(entry, ignore_errors=True)
        elif _GROK_RUNTIME.fullmatch(entry.name) and entry.is_dir() and not _is_dir_link(entry):
            lock = folder / f".lock-{entry.name}"
            used[entry.name] = (lock if lock.is_file() else entry).stat().st_mtime
    if len(used) < 2:
        return
    newest = max(used, key=used.__getitem__)
    for name, when in used.items():
        if name == newest or time.time() - when < _GROK_RUNTIME_KEEP_S:
            continue
        dropped = folder / f"{_DROPPED}{name}"
        (folder / name).rename(dropped)
        shutil.rmtree(dropped, ignore_errors=True)
        for mark in [*folder.glob(f".lock-{name}*"), *folder.glob(f".host-{name}*")]:
            mark.unlink(missing_ok=True)


def isolated_grok_runtime() -> Path:
    """Grok Build 2.x 가 자기 실행 환경을 푸는 폴더(D862) - 격리 홈들이 함께 쓴다.

    2.x 는 처음 도는 `GROK_HOME` 마다 401MB 를 새로 푼다(20초쯤, 2026-12-25 실측 2.0.25). 격리 홈은 노드마다 하나일 수 있어 그대로 두면 노드 수만큼 는다.
    사람의 `~/.grok/runtime` 을 가리키지 않는 까닭은 그 안에 잠금 파일을 쓰기 때문이다(사람의 홈에는 쓰지 않는다, D111). 1.x 는 이 이름을 모른다."""
    folder = _grok_folder("grok-runtime")
    try:
        _prune_grok_runtimes(folder)
    except OSError:
        pass                                                # 정리는 다음에 다시 한다 - 노드를 막지 않는다
    return folder


def isolated_grok_shell_home() -> Path:
    """grok 호출용 격리 HOME — 벤더 호환 계층의 개인 컨텍스트 흡수 차단(D89).

    `isolated_claude_home()` 과 **같은 수법이고 같은 이유**다. GROK_HOME 은 grok 자기
    설정(auth·config.toml)만 옮기고, `~/.claude/*` 계열은 여전히 HOME 기준으로 읽힌다.

    2026-08-12 실측 — nabla 가 실제로 쓰는 격리 홈에서 `grok inspect`:
        Project Instructions  └ ~/.claude/CLAUDE.md (global, ~7824 tokens) [claude]
        Permissions           └ Source: ~/.claude/settings.local.json  (64 loaded)
        Skills (62)
        MCP Servers (1)       └ mirra (stdio)  ~/.claude.json [claude]
    즉 개인 지시·개인 권한·개인 스킬·개인 MCP 서버가 `--permission-mode bypassPermissions`
    로 도는 노드에 전부 붙어 있었다(AGENTS.md 불변식 7 / D20 / D52 위반).

    같은 실측에서 차단 수단을 좁혔다. `[compat.claude] rules=false` 도, 환경변수
    `GROK_CLAUDE_*_ENABLED` 도 CLAUDE.md·settings 를 **못 막는다**(rules 용 env 는 이 버전에
    아예 없다 — 바이너리 `strings` 확인). **HOME 격리만 넷을 한꺼번에 막는다**:
        Project Instructions (1) — 워크스페이스 AGENTS.md 만 · Permissions Source: (none)
        MCP Servers (0) · Skills (23) — 전부 grok 자기 번들/제품 스킬, [claude] 태그 0건
    스킬이 0 이 아닌 건 정상이다. 기준은 개수가 아니라 **출처**다 — 개인 스킬(`cold-email`·
    `naver-leads` …)은 사라졌고, 남은 건 nabla 가 `_WORKFLOW_RULES` 로 **쓰라고 지시하는**
    `create-workflow` 같은 grok 내장이다.
    auth 는 GROK_HOME 에 있으므로 HOME 을 바꿔도 로그인은 그대로다(같은 실측에서 확인).

    노드별로 나누지 않는다 — 안에 아무것도 안 쓰므로 경합할 상태가 없다(claude 와 동일).
    """
    home = _grok_folder("grok-shell-home")
    # 이 dir 은 우리가 만든 빈 껍데기지만, grok 이 여기에 개인 파일을 만들어 두면 다음
    # 호출부터 그게 '개인 컨텍스트'가 된다 — 호출마다 확인해서 없앤다(claude 의 stale 처리와 동일).
    _drop_leftovers([home / name for name in _SHELL_HOME_CONTEXT])
    return home


def kept_sessions(family: str, instance: str | None) -> Path:
    """한 노드의 대화가 다음 걸음까지 남는 폴더 - 그 하네스의 홈은 걸음마다 새로 만들고 대화만 남긴다(D880). 앞 걸음이 홈에 적은 설정이 다음 걸음을 바꾸지 못한다."""
    folder = cli_home_root() / f"{family}-sessions{_safe_instance(instance)}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder.resolve()


def isolated_empty_home(name: str = "acp") -> Path:
    """빈 격리 HOME(D135) — 자기 설정 폴더는 환경변수로 따로 옮기지만 개인 스킬은 HOME 기준으로 찾는 에이전트용.

    `isolated_grok_shell_home()` 과 같은 수법이다. kimi 는 ACP 모드에서 `--skills-dir` 를 받아들이기만 하고 읽지 않았고
    (2026-09-28 실측, 2.1.1 — 빈 폴더를 줘도 목록이 같았다), `KIMI_CODE_HOME` 을 격리 홈으로 옮겨도 `~/.agents/skills` 의 개인
    스킬 열셋이 그대로 올라왔다. HOME 을 빈 폴더로 바꾸면 사라진다(로그인은 `KIMI_CODE_HOME` 에 있어 그대로다).
    ⚠️ 작업 폴더의 프로젝트 스킬은 이것으로 못 막는다 — 같은 실측에서 작업 폴더에 심은 스킬은 계속 보였다.
    """
    home = cli_home_root() / f"{_safe_instance(name).lstrip('-') or 'acp'}-empty-home"
    home.mkdir(parents=True, exist_ok=True)
    # 빈 껍데기여야 한다 — 에이전트가 여기에 개인 파일을 만들어 두면 다음 호출부터 그것이 개인 컨텍스트가 된다
    for leak in (".claude", ".claude.json", ".agents", ".cursor", ".codex", "AGENTS.md", "CLAUDE.md"):
        p = home / leak
        if p.is_symlink() or p.is_file():
            p.unlink()
        elif p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
    return home


# ── Hermes · OpenCode 격리(D721) ─────────────────────────────────────────
# 둘 다 HOME 이 아니라 자기 설정 폴더(Hermes `HERMES_HOME` · OpenCode 의 XDG 폴더)에서 개인 하네스를 읽는다. 그래서 claude · codex 처럼 자격만 잇는
# 격리 폴더를 만들고, 설정 파일은 **허용 목록의 키만** 옮긴다(벤더 TOML 정제는 뺄 키를 적지만 여기는 남길 키를 적는다 - 이름 모를 새 키가 개인 MCP 일 수 있다).

#: Hermes 격리 2차 방어. `HERMES_SAFE_MODE` 는 설정의 MCP 서버 · 플러그인 · 셸 훅을 끄고(ACP 세션이 주는 노드 MCP 는 남는다), `HERMES_IGNORE_RULES` 는
#: `-z` 경로의 AGENTS.md · SOUL.md · 기억 · 미리 읽는 스킬을 끈다(v0.20.2 설치본 소스 - ACP 경로는 이 이름을 읽지 않아 1차인 격리 홈이 막는다)
HERMES_ISOLATION_ENV = {"HERMES_SAFE_MODE": "1", "HERMES_IGNORE_RULES": "1"}
#: Hermes `config.yaml` 에서 옮기는 최상위 키 - 모델 · 제공자 선택뿐이다. `agent` 는 아래 두 하위 키만 옮긴다
_HERMES_CONFIG_KEYS = ("_config_version", "model", "providers", "custom_providers", "fallback_providers")
_HERMES_AGENT_KEYS = ("reasoning_effort", "reasoning_overrides")


def _hermes_config(text: str) -> Optional[str]:
    """Hermes `config.yaml` → 허용 목록만 남긴 YAML. 읽지 못하면 None(옮기지 않는다 - fail closed)."""
    import yaml

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return None
    out = {k: data[k] for k in _HERMES_CONFIG_KEYS if k in data}
    agent = data.get("agent")
    if isinstance(agent, dict):
        kept = {k: agent[k] for k in _HERMES_AGENT_KEYS if k in agent}
        if kept:
            out["agent"] = kept
    return yaml.safe_dump(out, allow_unicode=True, sort_keys=False)


def hermes_source_home(env: dict[str, str], argv: list[str] | None) -> tuple[Optional[Path], Optional[str]]:
    """그 실행이 격리 없이 읽었을 Hermes 프로필 폴더와 프로필 이름(루트면 None).

    규칙은 인벤토리 · 과금 판정과 같은 한 벌이다(`harness_inventory.hermes.profile_home` · `agent_billing._profile_of`). 폴더가 없거나
    argv 의 프로필 이름을 Hermes 가 받지 않으면 폴더는 None 이다 - 그때 격리 홈은 빈 채로 돌고 Hermes 가 로그인 · 모델 오류를 낸다."""
    from backend import agent_billing
    from backend.harness_inventory import hermes as inventory

    profile = agent_billing._profile_of(list(argv or ()))
    if profile is agent_billing._UNDECIDED:
        return None, None
    home = inventory.profile_home({}, profile, env=env)
    if isinstance(profile, str) and profile != inventory.DEFAULT_PROFILE:
        return home, profile
    if profile is None and home is not None and home.parent.name == "profiles":
        return home, home.name
    return home, None


def isolated_hermes_home(env: dict[str, str], argv: list[str] | None = None, *,
                         instance: str | None = None) -> Path:
    """Hermes 격리 프로필 폴더 - 어댑터가 `HERMES_HOME` 으로 준다.

    루트는 `cli_home_root()/hermes-home<노드>` 이고, 실행이 프로필을 쓰면 그 아래 `profiles/<이름>` 이다. Hermes 는 `HERMES_HOME` 의 부모가
    `profiles` 면 조부모를 루트로 보므로 argv 의 `--profile <이름>` 도 같은 폴더에 닿는다. 자격(`auth.json` · `.env`)은 실제 프로필 파일을
    가리키는 링크로 두고, `config.yaml` 은 모델 · 제공자 키만 옮긴다. 개인 SOUL · 기억 · 스킬 · MCP 서버 · 플러그인 · 셸 훅은 없다.
    2026-12-02 실측(v0.20.2, `prompt-size --platform acp`): 시스템 프롬프트 41,430 → 9,109자, 스킬 목차 · 기억 · 사용자 프로필 0, 모델은 그대로."""
    source, profile = hermes_source_home(env, argv)
    root = cli_home_root() / f"hermes-home{_safe_instance(instance)}"
    home = root / "profiles" / profile if profile else root
    home.mkdir(parents=True, exist_ok=True)
    clean = None
    if source is not None:
        # 실제 프로필에 없는 자격 파일은 잇지 않는다 - 링크가 없으면 Hermes 가 이 폴더에 빈 골격을 만들고, 그것을 사람의 프로필로 되쓰면 안 된다
        if (source / "auth.json").is_file():
            _share_file(source / "auth.json", home / "auth.json")
        if (source / ".env").is_file():
            _share_file(source / ".env", home / ".env", write_back=False)
        try:
            text = (source / "config.yaml").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            text = None
        clean = _hermes_config(text) if text is not None else None
    config = home / "config.yaml"
    if clean is None:
        config.unlink(missing_ok=True)
    elif not (config.is_file() and config.read_text(encoding="utf-8") == clean):
        config.write_text(clean, encoding="utf-8", newline="\n")
    # 기억은 노드 호출 사이에도 남기지 않는다 - 격리 노드가 앞 실행의 기억을 개인 문맥처럼 읽지 않게
    shutil.rmtree(home / "memories", ignore_errors=True)
    return home


#: OpenCode 가 따로 읽는 설정 위치 - 격리 실행에서 벗긴다(사람의 개인 설정 파일 · 폴더를 가리킨다)
OPENCODE_CONFIG_ENV = ("OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT")
#: OpenCode 격리 스위치. XDG 폴더만 옮겨도 `~/.claude/skills` · `~/.agents/skills` 는 실홈에서 따로 읽고(OpenCode 1.19.6 실측: 스킬 33 → 33),
#: 작업 폴더의 `opencode.json` · `.opencode/` 는 프로젝트 설정으로 올라온다. 아래 넷을 함께 걸어야 MCP 0 · 스킬 1(내장)이 된다. 1.x 의 프로젝트 플러그인은 그래도 돌아 그런 폴더에서는
#: 시작하지 않는다(D890 실측 1.19.6). 2.x 는 뒤의 둘을 모른다 - `opencode_cli.launch` 가 같은 일을 하는 정책으로 옮긴다
OPENCODE_ISOLATION_ENV = {"OPENCODE_DISABLE_CLAUDE_CODE": "1", "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
                          "OPENCODE_DISABLE_EXTERNAL_SKILLS": "1", "OPENCODE_PURE": "1"}
#: OpenCode 설정에서 옮기는 키 - 모델 · 제공자 선택뿐이다(`mcp` · `plugin` · `permission` · `agent` · `instructions` 는 개인 하네스다). `providers` 는 2.x 의 이름이다
_OPENCODE_CONFIG_KEYS = ("$schema", "model", "small_model", "provider", "providers", "enabled_providers", "disabled_providers")
#: 설정 글에서 다른 파일의 내용을 끌어오는 자리 - 상대 경로는 그 설정 파일의 폴더에서 센다(공식 문서의 Config › Files)
_OPENCODE_FILE = re.compile(r"\{file:(?![~/\\]|[A-Za-z]:)([^}]+)\}")
#: OpenCode 의 데이터베이스를 가리키는 이름. 없으면 데이터 폴더의 `opencode.db` 다
OPENCODE_DB = "OPENCODE_DB"


def _opencode_xdg(root: Path) -> dict[str, str]:
    return {"XDG_CONFIG_HOME": str(root / ".config"), "XDG_DATA_HOME": str(root / ".local" / "share"),
            "XDG_STATE_HOME": str(root / ".local" / "state")}


def _xdg_dir(env: dict[str, str], name: str, *fallback: str) -> Path:
    value = env.get(name)
    if value and Path(value).is_absolute():
        return Path(value)
    home = env.get("USERPROFILE" if sys.platform == "win32" else "HOME")
    return (Path(home) if home else Path.home()).joinpath(*fallback)


def _opencode_data(env: dict[str, str]) -> Path:
    return _xdg_dir(env, "XDG_DATA_HOME", ".local", "share") / "opencode"


def _opencode_sign_in(env: dict[str, str]) -> Optional[Path]:
    """OpenCode 2 의 로그인이 사는 데이터베이스. 거기 로그인한 적이 없거나 1.x 뿐이면 None 이다.

    2.x 는 `auth.json` 을 처음 한 번 옮겨 담고 다시 보지 않는다. 그 뒤의 로그인과 로그아웃은 이 데이터베이스에만 있어서, 격리 홈에 이은 `auth.json` 으로는 로그인이 없거나
    사람이 이미 끊은 옛 것이다. 자격을 옮겨 적으면 갱신될 때마다 한쪽이 끊기므로 파일 그대로 함께 쓴다(1.x 의 `auth.json` 을 잇는 것과 같다). 줄이 있는지만 보고 값은 읽지 않는다."""
    data = _opencode_data(env)
    path = data / (env.get(OPENCODE_DB) or "opencode.db")
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1)) as db:
            held = db.execute("SELECT EXISTS (SELECT 1 FROM credential)").fetchone()[0]     # 1.x 의 데이터베이스에는 이 표가 없다
    except (sqlite3.Error, OSError, ValueError):
        return None
    return path if held or (data / "auth.json").is_file() else None


def _opencode_config(data: dict) -> dict:
    """사람의 OpenCode 설정에서 모델 · 제공자 선택만 남긴다. 2.x 의 정책은 쓰지 않기로 한 제공자를 적은 것(`provider.use`)만 옮긴다 - `disabled_providers` 의 2.x 말이다."""
    kept = {key: data[key] for key in _OPENCODE_CONFIG_KEYS if key in data}
    rules = data.get("policies")
    limits = [rule for rule in rules if isinstance(rule, dict) and rule.get("action") == "provider.use"] if isinstance(rules, list) else []
    return {**kept, "policies": limits} if limits else kept


def _opencode_files(value: Any, folder: Path) -> Any:
    """`{file:…}` 의 상대 경로를 사람의 설정 폴더로 풀어 적는다 - 옮긴 설정은 다른 폴더에 있어 그대로 두면 빈 글이 된다(API 키를 파일에 둔 사람). 파일은 열지 않는다."""
    if isinstance(value, str):
        return _OPENCODE_FILE.sub(lambda found: "{file:" + (folder / found[1]).as_posix() + "}", value)
    if isinstance(value, dict):
        return {key: _opencode_files(held, folder) for key, held in value.items()}
    return [_opencode_files(held, folder) for held in value] if isinstance(value, list) else value


def isolated_opencode_home(env: dict[str, str], *, instance: str | None = None) -> Path:
    """OpenCode 격리 뿌리 - 어댑터가 그 아래 XDG 세 폴더를 준다(`_opencode_xdg`). HOME 은 사람의 것 그대로다(캐시 · 실행 파일 위치).

    1.x 의 로그인(`auth.json`)은 실제 데이터 폴더의 파일을 가리키는 링크이고(2.x 는 `_opencode_sign_in`), 설정은 모델 · 제공자 키만 옮긴다. 파일마다 제 이름으로
    옮기므로 합치는 일은 OpenCode 가 제 규칙대로 한다. 읽지 못하는 설정이 있으면 `opencode_cli.BrokenSettings` 다 - 빼고 돌면 이 PC 의 모델만 쓰게 해 둔 사람의 글이
    바깥 모델로 간다. 2026-12-02 실측(1.19.6): 개인 MCP 4 · 플러그인 1 · 스킬 33 → 0 · 0 · 1(내장), `opencode models` 는 그대로 목록을 낸다."""
    from backend import opencode_cli

    config_src = _xdg_dir(env, "XDG_CONFIG_HOME", ".config") / "opencode"
    data_src = _opencode_data(env)
    root = cli_home_root() / f"opencode-home{_safe_instance(instance)}"
    config_dst = root / ".config" / "opencode"
    data_dst = root / ".local" / "share" / "opencode"
    for d in (config_dst, data_dst, root / ".local" / "state"):
        d.mkdir(parents=True, exist_ok=True)
    if (data_src / "auth.json").is_file():
        _share_file(data_src / "auth.json", data_dst / "auth.json")
    for name in opencode_cli.SETTINGS_FILES:
        target = config_dst / name
        data = opencode_cli.read_settings(config_src / name)
        clean = None if data is None else json.dumps(_opencode_files(_opencode_config(data), config_src), ensure_ascii=False, indent=2) + "\n"
        if target.is_symlink() or clean is None:
            target.unlink(missing_ok=True)
        if clean is not None and not (target.is_file() and target.read_text(encoding="utf-8") == clean):
            target.write_text(clean, encoding="utf-8", newline="\n")
    # 정제본 밖의 설정 · 개인 폴더가 남지 않게 한다(OpenCode 가 여기에 스스로 만든 것 포함)
    for leak in ("plugin", "plugins", "skill", "skills", "agent", "agents", "command", "commands", "AGENTS.md"):
        p = config_dst / leak
        if p.is_symlink() or p.is_file():
            p.unlink()
        elif p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
    return root


def isolated_antigravity_home(real: Path | None = None, *, instance: str | None = None) -> Path:
    """antigravity(agy) 격리 홈 — 어댑터가 HOME과 Windows 홈 변수에 지정한다.

    로그인·설치 식별자·온보딩 캐시만 잇고 개인 brain/knowledge/conversations/
    history(cross-session 메모리·대화)는 두지 않아 개인 컨텍스트가 실험 노드에 새지 않게
    한다(실측: 실홈에선 개인 지시 '[DONE]' 규칙이 응답에 누수됐으나 격리 홈에선 사라짐).
    노드 role 은 어댑터가 프롬프트 프리앰블로 주입한다. instance 를 주면 노드별 별도 dir.

    로그인은 옛 판이면 토큰 파일이고, 1.6 부터는 OS 의 자격 저장소에 있다. 새 판은 `~/.gemini/antigravity-unified-session` 이라는 빈 파일이 있을 때만
    그 저장소를 본다(agy 1.6.3 실측) - 없으면 로그인된 PC 에서도 60초를 기다리다 "authentication failed or timed out" 으로 끝난다. 실홈과 똑같이 둔다.
    """
    real = real or (Path.home() / ".gemini" / "antigravity-cli")
    home = cli_home_root() / f"antigravity-home{_safe_instance(instance)}"
    ag = home / ".gemini" / "antigravity-cli"
    ag.mkdir(parents=True, exist_ok=True)
    for f in ("antigravity-oauth-token", "settings.json", "installation_id",
              "jetski_state.pbtxt", "last_check.timestamp"):
        _copy_if(real / f, ag / f)
    _copy_dir_if(real / "cache", ag / "cache")
    marker = "antigravity-unified-session"
    if (real.parent / marker).is_file():
        _copy_if(real.parent / marker, home / ".gemini" / marker)
    else:                                          # 옛 로그인으로 돌아갔으면 토큰 파일을 보게 한다
        (home / ".gemini" / marker).unlink(missing_ok=True)
    return home
