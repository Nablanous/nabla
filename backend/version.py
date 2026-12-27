"""앱 판 하나 — `pyproject.toml` 의 `[project].version` 이 정본이다(D145).

판을 말하는 자리(`/health` · FastAPI `app.version` · MCP·ACP `clientInfo` · CLI `--version` · TUI · 번들 머리)는 전부
이 함수를 부른다. 예전엔 판 문자열을 박은 자리 셋과 서로 다른 폴백 넷("dev" · 박은 판 · "unknown" · "0")이 따로 놀아서,
판을 올려도 어느 자리는 옛 판을 말했다.

읽는 순서가 중요하다. backend 옆 `pyproject.toml`(소스 체크아웃 · worktree · 설치본의 `resources/app` 이 모두 여기서 끝난다)을
먼저 읽고, 그것이 없을 때만 설치 메타데이터를 본다. editable 설치(`pip install -e .`)의 메타데이터는 설치한 순간의 판으로
굳어 있어서, 먼저 읽으면 판을 올린 뒤에도 재설치 전까지 옛 판을 말한다.
"""
from __future__ import annotations

import functools
import re
import subprocess
import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"
# 판을 끝내 모를 때 — PEP 440 의 로컬 판 꼴이라 어떤 판 비교기에도 "가장 낮은 판" 으로 읽힌다.
FALLBACK = "0+unknown"


_SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_REF_FORBIDDEN_RE = re.compile(r"[\x00-\x1f\x7f ~^:?*\[\\]|//|\.\.|@\{")
_REF_DEPTH = 5                                  # 심볼릭 참조를 따라가는 상한(git 과 같은 자리 - 고리를 끝없이 돌지 않게)


def _valid_ref(ref: str) -> bool:
    """`git check-ref-format` 의 핵심 규칙 — `refs/` 아래이고 역슬래시 · 제어문자 · `..` · `.lock` · 점으로 시작·끝나는 조각이 없다."""
    if not ref.startswith("refs/") or ref.endswith("/") or ref.endswith(".") or _REF_FORBIDDEN_RE.search(ref):
        return False
    parts = ref.split("/")
    return all(part and not part.startswith(".") and not part.endswith(".") and not part.endswith(".lock") for part in parts)


def _git_dirs(top: Path) -> tuple[Path, Path] | None:
    """`top/.git` 의 (git 폴더, 공용 폴더). 보통 체크아웃은 둘이 같고, worktree 는 `.git` 파일의 `gitdir:` 이 가리키는 폴더와 그 안 `commondir` 이 가리키는
    폴더다(상대 경로는 그 파일 옆에서 푼다). 모르는 꼴이면 None."""
    dot = top / ".git"
    if dot.is_dir():
        return dot, dot
    if not dot.is_file():
        return None
    text = dot.read_text(encoding="utf-8").strip()
    if not text.startswith("gitdir:"):
        return None
    gitdir = Path(text[len("gitdir:"):].strip())
    gitdir = gitdir if gitdir.is_absolute() else (top / gitdir)
    common = gitdir
    try:
        pointer = (gitdir / "commondir").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        pointer = ""
    if pointer:
        common = Path(pointer) if Path(pointer).is_absolute() else (gitdir / pointer)
    return gitdir, common


def _resolve_ref(gitdir: Path, common: Path, ref: str) -> str | None:
    """참조 하나의 커밋 - 낱개 참조 파일(이 worktree 의 것 먼저, 그다음 공용)과 `packed-refs` 에서 찾는다. 못 찾으면 None."""
    parts = ref.split("/")
    for base in dict.fromkeys((gitdir, common)):
        try:
            root = base.resolve()
            target = base.joinpath(*parts).resolve()
            if not target.is_relative_to(root):
                return None
            value = target.read_text(encoding="ascii").strip()
        except (FileNotFoundError, NotADirectoryError, UnicodeError, OSError, RuntimeError):
            continue
        return value
    try:
        packed = (common / "packed-refs").read_text(encoding="ascii")
    except (FileNotFoundError, UnicodeError):
        return None
    for line in packed.splitlines():
        if line.startswith(("#", "^")):
            continue
        sha, _, name = line.partition(" ")
        if name.strip() == ref:
            return sha.strip()
    return None


def _read_head(top: Path) -> str | None:
    """`git rev-parse HEAD` 를 띄우지 않고 읽은 HEAD 의 전체 커밋(소문자 16진수) - `.git` 폴더 · worktree 의 `gitdir:` 파일 · 낱개 참조 · `packed-refs` 만 안다.
    reftable · 깨진 참조 · 낯선 꼴은 None 이다(부른 쪽이 git 으로 다시 묻는다)."""
    dirs = _git_dirs(top)
    if dirs is None:
        return None
    gitdir, common = dirs
    value = (gitdir / "HEAD").read_text(encoding="ascii").strip()
    for _ in range(_REF_DEPTH):
        if not value.startswith("ref:"):
            return value if _SHA_RE.fullmatch(value) else None
        ref = value[len("ref:"):].strip()
        if not _valid_ref(ref):
            return None
        found = _resolve_ref(gitdir, common, ref)
        if found is None:
            return None
        value = found
    return None


@functools.lru_cache(maxsize=1)
def git_commit() -> str | None:
    """코드 체크아웃의 짧은 커밋. 설치본·git 부재는 신원을 모르는 것으로 남긴다. 먼저 `.git` 의 파일을 직접 읽고(git 프로세스 하나를 띄우는 데
    Windows 에서 수십 ms 가 든다), 그 꼴을 모르면 `git rev-parse` 에 묻는다."""
    # 체크아웃 안의 패키지 앱도 바깥 레포의 HEAD를 자기 코드로 오인하면 안 된다.
    if not (PYPROJECT.parent / ".git").exists():
        return None
    try:
        full = _read_head(PYPROJECT.parent)
    except (OSError, UnicodeError, ValueError, RuntimeError):
        full = None
    if full is not None:
        return full[:8]
    from backend._winexec import NO_WINDOW

    try:
        result = subprocess.run(["git", "rev-parse", "--short=8", "HEAD"],
                                cwd=PYPROJECT.parent, capture_output=True, text=True,
                                encoding="ascii", errors="replace", timeout=2, creationflags=NO_WINDOW)
        sha = result.stdout.strip()
        return sha if result.returncode == 0 and re.fullmatch(r"[0-9a-f]{8,40}", sha) else None
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return None


@functools.lru_cache(maxsize=1)
def app_version() -> str:
    """이 코드의 판. 프로세스당 한 번 읽는다(테스트는 `app_version.cache_clear()`)."""
    try:
        project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8")).get("project") or {}
        if project.get("name") == "nabla" and isinstance(project.get("version"), str):
            return project["version"]
    except (OSError, ValueError):  # 없는 파일 · 깨진 TOML(TOMLDecodeError 는 ValueError)
        pass
    try:
        from importlib.metadata import version

        return version("nabla")
    except Exception:  # noqa: BLE001 — 메타데이터도 없는 실행(낱개 복사본)에서도 돌아야 한다
        return FALLBACK
