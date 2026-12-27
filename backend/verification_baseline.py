"""팀 검증 기준선 보호(Protected Verification Baseline).

팀 검증 루프 · 평가자 · 팀 코딩 루틴이 선언한 검증 기준선(테스트 · 평가 정의 · 체크리스트 ·
픽스처 · 검증 설정/환경 파일 · 가드레일)을 작업 시작 시점에 판과 내용 해시로 고정한다.
작업 에이전트가 실행 도중 기준선을 고치면 자동으로 채택하지 않고 별도의 `verification_baseline`
승인 기록(`config/verification-baseline-approvals/`)을 올린다.
사람이 브라우저 세션으로 정확히 그 판(`old_baseline_hash -> new_baseline_hash`)을 승인한 뒤에만
새 기준선으로 채택하고 검증을 다시 실행한다. 재시도 · 재개 · 되감기에서 기준선을 다시 고정하지
않으며, 옛 기준선에서 통과한 검증 결과를 새 기준선의 통과 근거로 재사용하지 않는다.
"""
from __future__ import annotations

import copy
import errno
import fnmatch
import hashlib
import hmac
import json
import math
import os
import queue
import re
import select
import stat
import struct
import sys
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Mapping, Optional

from backend import atomic_io, audit, filelock, graph_util, safepath, storage
from backend import verification_baseline_key as signing
from backend.private_paths import private_directory

SCHEMA = 1
SIDECAR_FILE = "verification-baseline.json"
APPROVAL_KIND = "verification_baseline"
APPROVAL_PREFIX = "vba_"
UNRESOLVED_KIND = "verification_baseline"

MAX_FILES = 4096
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
_HASH_CHUNK_BYTES = 65536
MAX_APPROVAL_SECONDS = 86400
DEFAULT_APPROVAL_SECONDS = 3600

_HEX = re.compile(r"^[0-9a-f]{64}$")
_ID = re.compile(r"^vba_[0-9a-f]{64}$")
_SAFE_IDENT = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")

# 절대 읽거나 해시·승인 기록에 올리지 않는 비밀·자격 경로
_SECRET_DIR_NAMES = frozenset({
    ".cli-home", ".ssh", ".gnupg", ".aws", ".kube", ".codex", ".claude", ".grok",
    "agent-accounts", "verification-baseline-approvals", "hard-stop-approvals",
    signing.KEY_DIR,
})
_SECRET_FILE_NAMES = frozenset({
    ".env", "api-token", "api_token", ".credentials.json", "credentials.json",
    "auth.json", "secrets.json", ".secrets.json", "secret.json", ".secret.json",
    ".netrc", "_netrc", ".npmrc", ".pypirc", ".pgpass", ".htpasswd", ".dockercfg",
    "cookies.json", "cookies.txt", "token.json", "tokens.json",
    "service-account.json", "service_account.json",
    "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
})
_SECRET_EXTS = frozenset({".pem", ".key", ".p12", ".pfx", ".jks", ".secret", ".secrets", ".kdbx"})
_SECRET_PATH_PREFIXES = (
    ("inbox", "connections"),
    ("config", "api-token"),
    ("config", "agent-accounts"),
    ("config", "verification-baseline-approvals"),
    ("config", "hard-stop-approvals"),
)
_SECRET_FILE_SUFFIXES = (
    ".credentials.json", "_credentials.json", "-credentials.json",
    ".secrets.json", "_secrets.json", "-secrets.json",
    ".secret.json", "_secret.json", "-secret.json",
)

# 워크스페이스 탐색에서 건너뛰는 빌드·의존성·캐시 폴더
_SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "dist", "build", ".next", ".cache", "runs",
    ".tox", ".eggs", "coverage", "htmlcov", ".turbo", ".parcel-cache",
    ".svelte-kit", ".nuxt", "target", ".gradle",
})

# 폴더 이름으로 분류하는 검증·픽스처·체크리스트 영역
_FIXTURE_DIRS = frozenset({
    "fixtures", "__fixtures__", "testdata", "test_data", "golden", "__snapshots__", "snapshots",
})
_CHECKLIST_DIRS = frozenset({"checklists", "rubrics"})
_TEST_DIRS = frozenset({
    "tests", "test", "__tests__", "spec", "specs", "evals",
    "e2e", "integration_tests", "unit_tests",
})

# 검증 도구·러너 설정 파일 이름(소문자)
_CONFIG_EXACT_NAMES = frozenset({
    "pytest.ini", ".pytest.ini", "pyproject.toml", "setup.cfg", "setup.py",
    "tox.ini", "noxfile.py", "package.json", "tsconfig.json", "jsconfig.json",
    "ruff.toml", ".ruff.toml", "mypy.ini", ".mypy.ini", ".flake8",
    ".pylintrc", "pylintrc", ".coveragerc", "coverage.ini",
    "biome.json", "biome.jsonc", "makefile", "justfile",
    "cargo.toml", "go.mod", ".rspec", "guardrails.json",
})
_CONFIG_GLOBS = (
    "tsconfig.*.json", "vitest.config.*", "jest.config.*", "playwright.config.*",
    "cypress.config.*", "karma.conf.*", "babel.config.*", ".babelrc*",
    ".eslintrc*", "eslint.config.*", ".prettierrc*", "prettier.config.*",
    "phpunit.xml*", "test_config.*", "test-config.*", "test_settings.*",
    "test-settings.*", "settings.test.*", "*.test.config.*",
)


class ApprovalError(ValueError):
    """호스트 경로와 원문 값을 싣지 않는 공개 승인 오류."""

    def __init__(self, reason: str, message: str, status: int = 409):
        super().__init__(message)
        self.reason = reason
        self.status = status


class BaselineCollectionError(RuntimeError):
    """보호 대상 기준선 파일을 완전히 수집·해시할 수 없을 때 fail-closed 로 올리는 오류."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


class BaselineIntegrityError(BaselineCollectionError):
    """기존 보호 실행의 기준선 정본(sidecar)이 유실·손상·불일치할 때 fail-closed 로 올리는 오류."""


@dataclass(frozen=True)
class CheckResult:
    """현재 작업 공간·평가 정의를 활성 기준선과 비교한 결과."""

    intact: bool
    active_hash: str
    current_hash: str
    changes: list[dict[str, Any]]
    current_items: list[dict[str, Any]]
    worktree_drifts: list[dict[str, Any]] = field(default_factory=list)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_dump(value).encode("utf-8")).hexdigest()


def _bytes_sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _is_secret_path(rel_posix: str) -> bool:
    parts = PurePosixPath(rel_posix).parts
    if not parts:
        return True
    lower_parts = [p.lower() for p in parts]
    if any(p in _SECRET_DIR_NAMES for p in lower_parts):
        return True
    n_parts = len(lower_parts)
    for seq in _SECRET_PATH_PREFIXES:
        k = len(seq)
        if n_parts >= k and any(tuple(lower_parts[i:i + k]) == seq for i in range(n_parts - k + 1)):
            return True
    name = lower_parts[-1]
    if (name in _SECRET_FILE_NAMES
            or name.startswith((".env.", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "service-account", "service_account"))
            or name.endswith(_SECRET_FILE_SUFFIXES)):
        return True
    if PurePosixPath(name).suffix in _SECRET_EXTS:
        return True
    return False


def _normalize_rel(pattern: str) -> Optional[str]:
    if not isinstance(pattern, str):
        return None
    clean = pattern.strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    clean = clean.rstrip("/")
    if not clean or clean.startswith("/") or "\0" in clean:
        return None
    parts = PurePosixPath(clean).parts
    if any(p in ("..", "") for p in parts):
        return None
    return clean


def _is_glob(pattern: str) -> bool:
    return any(ch in pattern for ch in ("*", "?", "["))


def _match_segments(rel_parts: tuple[str, ...], pat_parts: tuple[str, ...]) -> bool:
    """POSIX 경로 세그먼트 단위 glob 매칭 — `**` 는 0개 이상의 중간 디렉터리에 일치한다."""
    memo: dict[tuple[int, int], bool] = {}

    def _rec(ri: int, pi: int) -> bool:
        key = (ri, pi)
        if key in memo:
            return memo[key]
        if pi == len(pat_parts):
            ans = ri == len(rel_parts)
        elif pat_parts[pi] == "**":
            ans = _rec(ri, pi + 1) or (ri < len(rel_parts) and _rec(ri + 1, pi))
        elif ri < len(rel_parts) and fnmatch.fnmatchcase(rel_parts[ri], pat_parts[pi]):
            ans = _rec(ri + 1, pi + 1)
        else:
            ans = False
        memo[key] = ans
        return ans

    return _rec(0, 0)


def _match_segments_skip_aware(
    parts: tuple[str, ...],
    pat_parts: tuple[str, ...],
    *,
    prefix_only: bool = False,
    dir_count: Optional[int] = None,
) -> bool:
    """POSIX 세그먼트 glob 매칭(prefix_only=True 면 디렉터리 접두 가능성 검사).

    `_SKIP_DIRS` 에 속한 디렉터리 세그먼트는 `**` 나 와일드카드로 삼킬 수 없고,
    패턴의 동일한 리터럴 세그먼트(`pat_parts[pi] == parts[ri]`)와 직접 대응할 때만 매칭된다.
    `.git` 세그먼트는 어떤 패턴에서도 허용하지 않는다.
    """
    n_dirs = len(parts) if dir_count is None else dir_count
    if any(parts[i] == ".git" for i in range(n_dirs)):
        return False
    memo: dict[tuple[int, int], bool] = {}

    def _rec(ri: int, pi: int) -> bool:
        key = (ri, pi)
        if key in memo:
            return memo[key]
        if ri == len(parts):
            ans = True if prefix_only else all(p == "**" for p in pat_parts[pi:])
        elif pi == len(pat_parts):
            ans = False
        else:
            seg = parts[ri]
            pseg = pat_parts[pi]
            is_skip_dir = ri < n_dirs and seg in _SKIP_DIRS
            if pseg == "**":
                # `**` 는 0개 소비 가능. skip 디렉터리는 건너뛰지 않고 리터럴 세그먼트로만 대응해야 한다.
                ans = _rec(ri, pi + 1) or (not is_skip_dir and _rec(ri + 1, pi))
            elif is_skip_dir:
                ans = (pseg == seg) and _rec(ri + 1, pi + 1)
            elif fnmatch.fnmatchcase(seg, pseg):
                ans = _rec(ri + 1, pi + 1)
            else:
                ans = False
        memo[key] = ans
        return ans

    return _rec(0, 0)


def _match_pattern(rel_posix: str, pattern: str) -> bool:
    if pattern == rel_posix:
        return True
    if pattern.endswith("/**"):
        prefix = pattern[:-3]
        if rel_posix == prefix or rel_posix.startswith(prefix + "/"):
            return True
    if "/" not in pattern:
        return fnmatch.fnmatchcase(PurePosixPath(rel_posix).name, pattern)
    return _match_segments(PurePosixPath(rel_posix).parts, PurePosixPath(pattern).parts)


def _match_pattern_skip_aware(rel_posix: str, pattern: str) -> bool:
    """`_SKIP_DIRS` 세그먼트를 리터럴로 직접 선언한 패턴만 허용하는 파일 경로 매칭."""
    parts = PurePosixPath(rel_posix).parts
    if not parts:
        return False
    dir_count = len(parts) - 1
    if any(parts[i] == ".git" for i in range(dir_count)):
        return False
    has_skip = any(parts[i] in _SKIP_DIRS for i in range(dir_count))
    if not has_skip:
        return _match_pattern(rel_posix, pattern)
    if "/" not in pattern:
        return False
    return _match_segments_skip_aware(
        parts,
        PurePosixPath(pattern).parts,
        prefix_only=False,
        dir_count=dir_count,
    )


def _dir_explicitly_declared_for_spec(rel_posix: str, declared: Mapping[str, list[str]]) -> bool:
    """`_SKIP_DIRS` 를 포함한 디렉터리라도 선언 패턴이 해당 skip 세그먼트를 리터럴로 지정하면 True."""
    if not rel_posix or _is_secret_path(rel_posix):
        return False
    dir_parts = PurePosixPath(rel_posix).parts
    if ".git" in dir_parts:
        return False
    for key in ("paths", "fixtures", "configs", "checklists"):
        for pat in declared.get(key) or []:
            if "/" not in pat:
                continue
            if _match_segments_skip_aware(dir_parts, PurePosixPath(pat).parts, prefix_only=True):
                return True
    return False


def _is_protected_dir_rel(rel_posix: str, declared: Mapping[str, list[str]]) -> bool:
    """디렉터리 `rel_posix` 가 보호 영역(테스트·픽스처·체크리스트·선언 패턴 대상)인지 판별한다."""
    if not rel_posix or _is_secret_path(rel_posix):
        return False
    dir_parts = PurePosixPath(rel_posix).parts
    if ".git" in dir_parts:
        return False
    has_skip = any(seg in _SKIP_DIRS for seg in dir_parts)
    if not has_skip:
        parts_lower = [part.lower() for part in dir_parts]
        if set(parts_lower) & (_TEST_DIRS | _FIXTURE_DIRS | _CHECKLIST_DIRS):
            return True
    for key in ("paths", "fixtures", "configs", "checklists"):
        for pat in declared.get(key) or []:
            if "/" not in pat:
                continue
            # 탐색 가능한 접두사(**)와 실제 보호 파일을 바로 담는 디렉터리는 다르다.
            parent = PurePosixPath(pat).parts[:-1]
            if _match_segments_skip_aware(dir_parts, parent):
                return True
    return False


def _dir_may_hold_protected(rel_posix: str, declared: Mapping[str, list[str]]) -> bool:
    """폴더 `rel_posix` 아래에 보호 파일이 놓일 수 있는가. 기준선 수집이 링크 폴더를 거부하는 규칙과 같다.

    `_is_protected_dir_rel` 과 달리 선언 패턴의 접두 폴더 전체를 포함한다(링크 하나로 그 아래가 통째로 바뀐다).
    """
    if not rel_posix or _is_secret_path(rel_posix):
        return False
    dir_parts = PurePosixPath(rel_posix).parts
    if ".git" in dir_parts:
        return False
    if not any(seg in _SKIP_DIRS for seg in dir_parts):
        if {part.lower() for part in dir_parts} & (_TEST_DIRS | _FIXTURE_DIRS | _CHECKLIST_DIRS):
            return True
    for key in ("paths", "fixtures", "configs", "checklists"):
        for pat in declared.get(key) or []:
            if "/" in pat and _match_segments_skip_aware(dir_parts, PurePosixPath(pat).parts, prefix_only=True):
                return True
    return False


def _tree_has_protected_descendant(
    target_root: Path, rel_posix: str, declared: Mapping[str, list[str]],
) -> bool:
    """`target_root` 를 `rel_posix` 자리에 놓았을 때 보호 대상(선언 · 자동 탐지)이 생기는지 제한 스캔으로 확인한다."""
    seen_dirs: set[Path] = set()
    inspected = 0
    for walk_root, walk_dirs, walk_files in os.walk(target_root, followlinks=False):
        cur_walk = Path(walk_root)
        try:
            resolved_walk = cur_walk.resolve()
        except OSError:
            continue
        if resolved_walk in seen_dirs:
            walk_dirs[:] = []
            continue
        seen_dirs.add(resolved_walk)
        try:
            sub_prefix = cur_walk.relative_to(target_root).as_posix()
        except ValueError:
            sub_prefix = ""
        base_rel = rel_posix if sub_prefix in ("", ".") else f"{rel_posix}/{sub_prefix}"
        next_walk_dirs: list[str] = []
        for wd in sorted(walk_dirs):
            if wd == ".git" or wd.lower() in _SECRET_DIR_NAMES:
                continue
            cand_dir_rel = f"{base_rel}/{wd}"
            if wd in _SKIP_DIRS and not _dir_explicitly_declared_for_spec(cand_dir_rel, declared):
                continue
            next_walk_dirs.append(wd)
        walk_dirs[:] = next_walk_dirs
        for wf in walk_files:
            inspected += 1
            if inspected > MAX_FILES:
                return True
            if _path_matches_declared_or_auto(f"{base_rel}/{wf}", declared):
                return True
    return False


def _symlink_dir_has_protected_descendant(
    link_dir: Path, rel_posix: str, declared: Mapping[str, list[str]],
) -> bool:
    """심볼릭 링크 · 정션 폴더가 가리키는 곳에 자동 탐지 대상(테스트·픽스처·설정)이 들어 있는지 확인한다."""
    try:
        target_root = link_dir.resolve(strict=True)
    except OSError:
        return False
    if not target_root.is_dir():
        return False
    return _tree_has_protected_descendant(target_root, rel_posix, declared)


def _link_exposes_protected(
    rel_posix: str, target: Optional[str], declared: Mapping[str, list[str]],
) -> bool:
    """평가 중 생긴 링크가 보호 영역을 바꿀 수 있는가. 이름 · 위치가 보호 폴더이거나 대상 안에 보호 파일이 있으면 그렇다."""
    if _dir_may_hold_protected(rel_posix, declared):
        return True
    if not target:
        return False
    return _symlink_dir_has_protected_descendant(Path(target), rel_posix, declared)


def _read_link(path: Path) -> tuple[bool, Optional[str]]:
    """(이미 사라졌는가, 링크 대상의 절대 경로). 링크가 아니면 대상은 None 이다.

    링크가 곧 사라져도 무엇을 가리켰는지 판정할 수 있게 알림을 받자마자 읽는다.
    """
    try:
        raw = os.readlink(path)
    except FileNotFoundError:
        return True, None
    except (OSError, ValueError):
        return False, None
    raw = os.fsdecode(raw)
    if not os.path.isabs(raw):
        raw = os.path.join(os.path.dirname(os.path.abspath(path)), raw)
    return False, os.path.abspath(raw)


def _link_target(path: Path) -> Optional[str]:
    """링크(심볼릭 링크 · 정션)면 대상의 절대 경로, 아니면 None."""
    return _read_link(path)[1]


def _is_link_stat(st: os.stat_result) -> bool:
    """심볼릭 링크이거나 Windows 정션(이름 대리 재분석 지점)인 항목."""
    if stat.S_ISLNK(st.st_mode):
        return True
    mount_point = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    return bool(getattr(st, "st_reparse_tag", 0) == mount_point)


def classify_workspace_path(rel_posix: str) -> Optional[str]:
    """워크스페이스 상대 경로가 검증 기준선 범주에 속하면 범주 이름을 돌려준다."""
    if _is_secret_path(rel_posix):
        return None
    p = PurePosixPath(rel_posix)
    parts_lower = [part.lower() for part in p.parts]
    dirs_lower = set(parts_lower[:-1])
    name_lower = parts_lower[-1]

    # 픽스처 · 스냅샷 · 골든 · conftest (테스트 폴더 안에 있어도 픽스처로 정확히 분류)
    if dirs_lower & _FIXTURE_DIRS:
        return "fixture"
    if (name_lower == "conftest.py"
            or ".fixture." in name_lower or ".fixtures." in name_lower
            or ".golden." in name_lower or name_lower.endswith((".snap", ".golden"))):
        return "fixture"

    # 체크리스트 · 루브릭
    if dirs_lower & _CHECKLIST_DIRS:
        return "checklist"
    if (("checklist" in name_lower or "rubric" in name_lower)
            and p.suffix.lower() in {".md", ".json", ".yaml", ".yml", ".txt"}):
        return "checklist"

    # 검증 도구 · 러너 설정 파일
    if name_lower in _CONFIG_EXACT_NAMES:
        return "config"
    if any(fnmatch.fnmatchcase(name_lower, pat) for pat in _CONFIG_GLOBS):
        return "config"
    if len(parts_lower) >= 2 and parts_lower[0] == "config":
        if (name_lower == "guardrails.json"
                or name_lower.startswith(("test", "eval", "verify", "verification"))):
            return "config"

    # 테스트 · 스펙 · 평가 파일
    if dirs_lower & _TEST_DIRS:
        return "verification_file"
    if (name_lower.startswith("test_") and p.suffix.lower() == ".py"
            or name_lower.endswith(("_test.py", "_test.go", ".eval.json", ".eval.yaml", ".eval.yml"))
            or ".test." in name_lower or ".spec." in name_lower):
        return "verification_file"
    return None


def declared_spec(structure: dict[str, Any] | None) -> dict[str, list[str]]:
    """`policy.verification_baseline` 의 선언을 정규화해 읽는다. 끄기/제외 키는 존재하지 않는다."""
    out: dict[str, list[str]] = {"paths": [], "fixtures": [], "configs": [], "checklists": [], "evals": []}
    if not isinstance(structure, dict):
        return out
    policy = structure.get("policy")
    if not isinstance(policy, dict):
        return out
    raw = policy.get("verification_baseline")
    if not isinstance(raw, dict):
        return out
    for key in ("paths", "fixtures", "configs", "checklists"):
        vals = raw.get(key)
        if isinstance(vals, list):
            cleaned = []
            for item in vals:
                norm = _normalize_rel(item)
                if norm and not any(map(_is_secret_path, (norm, safepath.opened_path(norm)))) and norm not in cleaned:
                    cleaned.append(norm)
            out[key] = cleaned
    evals = raw.get("evals")
    if isinstance(evals, list):
        out["evals"] = list(dict.fromkeys(e for e in evals if isinstance(e, str) and e.strip()))
    return out


def _has_attached_evals(structure: dict[str, Any] | None) -> bool:
    """팀 노드에 사후 Eval 정의가 부착되어 있는지 판별한다."""
    if not isinstance(structure, dict):
        return False
    graph = structure.get("graph")
    if not isinstance(graph, dict):
        return False
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        ctx = node.get("repository_context") if isinstance(node.get("repository_context"), dict) else {}
        if node.get("evals") or node.get("agent_evals") or ctx.get("evals"):
            return True
    return False


def evaluator_node_ids(structure: dict[str, Any] | None) -> list[str]:
    """팀 그래프에서 검증자·평가자 역할을 맡는 노드 id 목록.

    사후 Eval 만 부착한 일반 작업 노드(예: 산문 출력 coder)는 평가자로 오인하지 않는다. 스웜(D765)의 일꾼도 아니다 — 검증이 본업이어도
    그 답은 코디네이터에게 갈 뿐 run 을 통과시키거나 막지 않는다.
    """
    if not isinstance(structure, dict):
        return []
    graph = structure.get("graph")
    if not isinstance(graph, dict):
        return []
    nodes = [n for n in (graph.get("nodes") or []) if isinstance(n, dict) and isinstance(n.get("id"), str)]
    edges = [e for e in (graph.get("edges") or []) if isinstance(e, dict)]
    node_ids = [n["id"] for n in nodes]
    loop_idxs = graph_util.loop_edge_indices(node_ids, edges)
    hired = graph_util.swarm_workers(nodes)
    found: list[str] = []

    def add(nid: str) -> None:
        if nid and nid not in found and nid not in hired:
            found.append(nid)

    for idx in sorted(loop_idxs):
        edge = edges[idx]
        if edge.get("condition") is not None and isinstance(edge.get("from"), str):
            add(edge["from"])
    for node in nodes:
        nid = node["id"]
        if node.get("task_kind") == "verification" or node.get("rubric"):
            add(nid)
    return found


def is_in_scope(
    structure: dict[str, Any] | None,
    *,
    mode: Optional[str] = None,
    source: Optional[str] = None,
    chat_session_id: Optional[str] = None,
    workspace: Optional[Path] = None,
    permission: Optional[str] = None,
) -> bool:
    """팀 검증 루프 · 평가자 · 팀 코딩 루틴인지 판정한다.

    명시 기준선 · 평가자 · 사후 Eval 을 가진 팀은 호출자가 `mode="chat"` 이나 `source="chat"` 을
    넘겨도 보호를 끌 수 없다. 일반 Chat / 자유 대화(선언·평가자·Eval 없음)만 범위 밖이다.
    """
    if not isinstance(structure, dict):
        return False
    graph = structure.get("graph")
    if not isinstance(graph, dict):
        return False
    nodes = [n for n in (graph.get("nodes") or []) if isinstance(n, dict)]
    if not nodes:
        return False
    decl = declared_spec(structure)
    has_explicit = any(decl[k] for k in decl)
    if has_explicit:
        return True
    if evaluator_node_ids(structure) or _has_attached_evals(structure):
        return True
    # 일반 Chat / 자유 대화(명시 기준선 · 평가자 · 부착 Eval 없음)는 보호 범위 밖
    if mode == "chat" or source == "chat" or bool(chat_session_id):
        return False
    # 팀 코딩 루틴(workspace + 쓰기 권한)은 선언된 프로젝트 테스트/설정 기준선을 자동 보호한다
    # raw 는 프롬프트 조립 방식이다. 한 노드짜리 쓰기 루틴에도 같은 기준선을 적용한다.
    if source == "automation" and workspace is not None and permission in ("edits", "full"):
        return True
    return False


def _read_file_meta(path: Path, *, max_line_bytes: int = MAX_FILE_BYTES) -> tuple[str, int, Optional[int]]:
    """파일 원문을 저장하지 않고 전체 내용의 스트리밍 SHA-256 해시 · 크기 · 텍스트 줄 수만 계산한다.

    크기 상한을 넘는 파일도 크기 기반 근사가 아니라 전체 내용을 스트리밍 해시한다.
    읽기 실패는 조용히 넘기지 않고 `BaselineCollectionError` 로 fail-closed 처리한다.
    """
    try:
        st = path.stat()
    except OSError as exc:
        raise BaselineCollectionError("unreadable_file", f"Could not stat protected baseline file: {exc}") from None
    hasher = hashlib.sha256()
    size = 0
    collect_lines = st.st_size <= max_line_bytes
    chunks: list[bytes] = []
    try:
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(_HASH_CHUNK_BYTES)
                if not chunk:
                    break
                hasher.update(chunk)
                size += len(chunk)
                if collect_lines:
                    if size > max_line_bytes or b"\0" in chunk:
                        collect_lines = False
                        chunks.clear()
                    else:
                        chunks.append(chunk)
    except OSError as exc:
        raise BaselineCollectionError("unreadable_file", f"Could not read protected baseline file: {exc}") from None
    line_count: Optional[int] = None
    if collect_lines:
        try:
            text = b"".join(chunks).decode("utf-8")
            line_count = len(text.splitlines())
        except UnicodeDecodeError:
            line_count = None
    return hasher.hexdigest(), size, line_count


def capture_workspace_items(
    workspace: Path,
    declared: Mapping[str, list[str]],
) -> list[dict[str, Any]]:
    """작업 폴더의 검증 파일 · 픽스처 · 체크리스트 · 설정 파일의 해시 목록을 수집한다.

    파일 수 또는 전체 용량 상한을 초과하면 불완전한 스냅샷을 정상으로 인정하지 않고
    `BaselineCollectionError` 를 올려 fail-closed 처리한다.
    """
    root = Path(workspace)
    try:
        root_st = root.stat()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise BaselineCollectionError(
            "workspace_unreadable",
            f"Could not access verification baseline workspace: {exc}",
        ) from None
    if not stat.S_ISDIR(root_st.st_mode):
        raise BaselineCollectionError(
            "workspace_unreadable",
            "Verification baseline workspace path is not a directory",
        )
    declared_groups: list[tuple[str, list[str]]] = [
        ("fixture", list(declared.get("fixtures") or [])),
        ("config", list(declared.get("configs") or [])),
        ("checklist", list(declared.get("checklists") or [])),
        ("verification_file", list(declared.get("paths") or [])),
    ]
    items_by_path: dict[str, dict[str, Any]] = {}
    total_bytes = 0
    file_count = 0

    def _declared_category(rel_posix: str) -> Optional[str]:
        for cat, pats in declared_groups:
            for pat in pats:
                if _match_pattern_skip_aware(rel_posix, pat):
                    return cat
        return None

    def _account_file(rel_posix: str, cat: str, full: Path) -> dict[str, Any]:
        nonlocal total_bytes, file_count
        if file_count >= MAX_FILES:
            raise BaselineCollectionError(
                "too_many_files",
                f"Protected verification baseline exceeded file limit ({MAX_FILES})",
            )
        try:
            st = full.stat()
        except OSError as exc:
            raise BaselineCollectionError(
                "unreadable_file",
                f"Could not stat protected baseline file '{rel_posix}': {exc}",
            ) from None
        if total_bytes + st.st_size > MAX_TOTAL_BYTES:
            raise BaselineCollectionError(
                "total_bytes_exceeded",
                f"Protected verification baseline exceeded total byte limit ({MAX_TOTAL_BYTES})",
            )
        sha, size, line_count = _read_file_meta(full)
        if total_bytes + size > MAX_TOTAL_BYTES:
            raise BaselineCollectionError(
                "total_bytes_exceeded",
                f"Protected verification baseline exceeded total byte limit ({MAX_TOTAL_BYTES})",
            )
        total_bytes += size
        file_count += 1
        entry: dict[str, Any] = {
            "kind": "workspace_file",
            "category": cat,
            "path": rel_posix,
            "sha256": sha,
            "size": size,
        }
        if line_count is not None:
            entry["line_count"] = line_count
        return entry

    def _on_walk_error(exc: OSError) -> None:
        raise BaselineCollectionError(
            "directory_walk_error",
            f"Could not traverse workspace directory for verification baseline: {exc}",
        ) from None

    def _dir_explicitly_declared(rel_posix: str) -> bool:
        """`_SKIP_DIRS` 에 속한 디렉터리라도 명시 선언 경로/glob 이 그 디렉터리 이름을 직접 지정하면 탐색을 허용한다."""
        if _is_secret_path(rel_posix):
            return False
        dir_parts = PurePosixPath(rel_posix).parts
        if ".git" in dir_parts:
            return False
        for _, pats in declared_groups:
            for pat in pats:
                if "/" not in pat:
                    continue
                if _match_segments_skip_aware(dir_parts, PurePosixPath(pat).parts, prefix_only=True):
                    return True
        return False

    for dirpath, dirnames, filenames in os.walk(root, onerror=_on_walk_error):
        cur_dir = Path(dirpath)
        try:
            cur_rel_posix = cur_dir.relative_to(root).as_posix()
        except ValueError:
            cur_rel_posix = ""
        cur_in_skip = cur_rel_posix not in ("", ".") and any(
            seg in _SKIP_DIRS for seg in PurePosixPath(cur_rel_posix).parts
        )
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d == ".git" or d.lower() in _SECRET_DIR_NAMES:
                continue
            sub = cur_dir / d
            try:
                sub_rel = sub.relative_to(root).as_posix()
            except ValueError:
                continue
            if _is_secret_path(sub_rel):
                continue
            if (d in _SKIP_DIRS or cur_in_skip) and not _dir_explicitly_declared(sub_rel):
                continue
            try:
                dst = sub.lstat()
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise BaselineCollectionError(
                    "directory_walk_error",
                    f"Could not inspect workspace directory '{sub_rel}': {exc}",
                ) from None
            if stat.S_ISLNK(dst.st_mode) or (hasattr(sub, "is_junction") and sub.is_junction()):
                if (_dir_may_hold_protected(sub_rel, declared)
                        or _symlink_dir_has_protected_descendant(sub, sub_rel, declared)):
                    raise BaselineCollectionError(
                        "symlink_rejected",
                        f"Protected verification baseline directory '{sub_rel}' must not be a symlink",
                    )
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs
        for fname in sorted(filenames):
            full = cur_dir / fname
            try:
                rel_posix = full.relative_to(root).as_posix()
            except ValueError:
                continue
            if _is_secret_path(rel_posix):
                continue
            cat = _declared_category(rel_posix) if cur_in_skip else (_declared_category(rel_posix) or classify_workspace_path(rel_posix))
            if cat is None:
                continue
            try:
                lst = full.lstat()
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise BaselineCollectionError(
                    "unreadable_file",
                    f"Could not inspect protected baseline file '{rel_posix}': {exc}",
                ) from None
            if stat.S_ISLNK(lst.st_mode) or (hasattr(full, "is_junction") and full.is_junction()):
                raise BaselineCollectionError(
                    "symlink_rejected",
                    f"Protected verification baseline path '{rel_posix}' must not be a symlink",
                )
            try:
                if not safepath.inside(root, full):
                    raise BaselineCollectionError(
                        "symlink_rejected",
                        f"Protected verification baseline path '{rel_posix}' resolves outside workspace",
                    )
            except OSError as exc:
                raise BaselineCollectionError(
                    "unreadable_file",
                    f"Could not resolve protected baseline file '{rel_posix}': {exc}",
                ) from None
            items_by_path[rel_posix] = _account_file(rel_posix, cat, full)

    # 명시 선언된 단일 파일이 시작 시점에 아직 없더라도 `absent` 로 고정해 사후 추가를 감지한다
    for cat, pats in declared_groups:
        for pat in pats:
            if _is_glob(pat) or pat in items_by_path or _is_secret_path(pat):
                continue
            candidate = root / Path(*PurePosixPath(pat).parts)
            if not safepath.inside(root, candidate):
                continue
            # 짧은 이름(`ENV~1`)이나 링크된 폴더로 적힌 선언은 풀어 본 이름으로 다시 본다
            if _is_secret_path(safepath._resolved(candidate).relative_to(safepath._resolved(root)).as_posix()):
                continue
            try:
                cst = candidate.lstat()
            except FileNotFoundError:
                items_by_path[pat] = {
                    "kind": "workspace_file",
                    "category": cat,
                    "path": pat,
                    "sha256": "absent",
                    "size": 0,
                }
                continue
            except OSError as exc:
                raise BaselineCollectionError(
                    "unreadable_file",
                    f"Could not inspect declared verification baseline path '{pat}': {exc}",
                ) from None
            if stat.S_ISLNK(cst.st_mode) or (hasattr(candidate, "is_junction") and candidate.is_junction()):
                raise BaselineCollectionError(
                    "symlink_rejected",
                    f"Declared verification baseline path '{pat}' must not be a symlink",
                )
            if stat.S_ISREG(cst.st_mode):
                items_by_path[pat] = _account_file(pat, cat, candidate)
            else:
                raise BaselineCollectionError(
                    "unreadable_file",
                    f"Declared verification baseline path '{pat}' is not a regular file",
                )

    return [items_by_path[k] for k in sorted(items_by_path)]


def _git_path_input(paths: list[str]) -> bytes:
    return b"".join(p.encode("utf-8", "surrogateescape") + b"\0" for p in paths)


def ignored_workspace_files(repo: Path, paths: list[str]) -> set[str]:
    """색인에 없는 무시 파일만 한 번에 찾는다. 판단할 수 없으면 게시 예외를 주지 않는다."""
    if not paths or not (repo / ".git").exists():
        return set()
    from backend import integration_check

    try:
        _, raw = integration_check._git(
            repo, "check-ignore", "-z", "--stdin", ok=(0, 1), data=_git_path_input(paths),
            env={"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull},
        )
    except integration_check._Unchecked:
        return set()
    return {p.decode("utf-8", "surrogateescape") for p in raw.split(b"\0") if p}


def _checkout_eol_config(repo: Path) -> dict[str, str]:
    """실제 checkout 에 쓰이는 두 줄바꿈 값만 읽는다. 전역 설정 파일을 게시 명령에 넘기지 않는다."""
    from backend import integration_check

    _, raw = integration_check._git(
        repo, "config", "-z", "--get-regexp", r"^core\.(autocrlf|eol)$", ok=(0, 1),
    )
    config: dict[str, str] = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        key, sep, value = record.decode("ascii").partition("\n")
        value = value.lower()
        if key == "core.autocrlf":
            if not sep or value in ("yes", "on", "1"):
                value = "true"
            elif value in ("", "no", "off", "0"):
                value = "false"
            if value not in ("true", "false", "input"):
                raise ValueError("Invalid Git core.autocrlf")
        elif key != "core.eol" or value not in ("crlf", "lf", "native"):
            raise ValueError("Invalid Git core.eol")
        config[key] = value
    return config


def _crlf_checkout_paths(
    worktree: Path, original: dict[str, dict[str, Any]], current: dict[str, dict[str, Any]],
) -> set[str]:
    """원본 LF 해시를 그대로 재현하는 Git CRLF 체크아웃만 허용한다. 이진·혼합 줄바꿈은 제외한다."""
    candidates = [
        rel for rel, it in current.items()
        if rel in original and it["size"] > original[rel]["size"] and original[rel]["sha256"] != "absent"
    ]
    if not candidates or not (worktree / ".git").is_file():
        return set()
    from backend import integration_check

    try:
        config = _checkout_eol_config(worktree)
        _, raw = integration_check._git(
            worktree, "check-attr", "--source=HEAD", "-z", "--stdin", "text", "eol",
            data=_git_path_input(candidates),
        )
    except (integration_check._Unchecked, ValueError):
        return set()
    autocrlf = config.get("core.autocrlf", "false")
    default_eol = config.get("core.eol", "native")
    text_crlf = autocrlf == "true" or (
        autocrlf == "false" and (default_eol == "crlf" or (default_eol == "native" and os.name == "nt"))
    )
    attrs: dict[str, dict[bytes, bytes]] = {}
    fields = raw.split(b"\0")
    for path, key, value in zip(fields[::3], fields[1::3], fields[2::3]):
        attrs.setdefault(path.decode("utf-8", "surrogateescape"), {})[key] = value
    converted = set()
    for rel in candidates:
        rules = attrs.get(rel, {})
        if rules.get(b"text") in (None, b"unset"):
            continue
        eol = rules.get(b"eol")
        text = rules[b"text"]
        implied_crlf = autocrlf == "true" if text == b"unspecified" else text_crlf
        if eol != b"crlf" and not (eol == b"unspecified" and implied_crlf):
            continue
        # 줄 수 집계 상한보다 큰 파일도 청크 경계의 CRLF 를 보존하며 전체 해시로 대조한다.
        disk, lf = hashlib.sha256(), hashlib.sha256()
        pending = b""
        try:
            with (worktree / rel).open("rb") as fh:
                while chunk := fh.read(_HASH_CHUNK_BYTES):
                    disk.update(chunk)
                    chunk = pending + chunk
                    pending = b"\r" if chunk.endswith(b"\r") else b""
                    if pending:
                        chunk = chunk[:-1]
                    normalized = chunk.replace(b"\r\n", b"\n")
                    if b"\0" in normalized or b"\r" in normalized or normalized.replace(b"\n", b"\r\n") != chunk:
                        break
                    lf.update(normalized)
                else:
                    if (not pending and disk.hexdigest() == current[rel]["sha256"]
                            and lf.hexdigest() == original[rel]["sha256"]):
                        converted.add(rel)
        except OSError:
            continue
    return converted


def _checkout_hashes(
    repo: Path, tree: str, paths: list[str], *, git_bytes: Callable[..., bytes],
) -> dict[str, tuple[str, int]]:
    """지정한 트리의 속성으로 보호 파일만 일괄 체크아웃한다. 실제 색인과 작업 폴더는 건드리지 않는다."""
    if not paths:
        return {}
    with tempfile.TemporaryDirectory(prefix="nabla-vb-") as tmp:
        dest = Path(tmp) / "checkout"
        dest.mkdir()
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index"), "GIT_WORK_TREE": str(dest)}
        git_bytes(repo, "read-tree", tree, extra_env=env)
        eol_args = [arg for k, v in _checkout_eol_config(repo).items() for arg in ("-c", f"{k}={v}")]
        git_bytes(
            repo, *eol_args, f"--attr-source={tree}", "checkout-index", "--stdin", "-z",
            extra_env=env, stdin_bytes=_git_path_input(paths),
        )
        hashes = {}
        total = 0
        for rel in paths:
            path = dest / rel
            if not safepath.inside(dest, path) or not stat.S_ISREG(path.lstat().st_mode):
                raise BaselineCollectionError("git_tree_read_error", "Invalid protected checkout path")
            total += path.stat().st_size
            if total > MAX_TOTAL_BYTES:
                raise BaselineCollectionError("total_bytes_exceeded", "Protected checkout exceeds size limit")
            digest, size, _ = _read_file_meta(path, max_line_bytes=0)
            hashes[rel] = digest, size
        return hashes


def capture_git_tree_items(
    repo: Path,
    tree_oid: str,
    declared: Mapping[str, list[str]],
    *,
    git_bytes: Callable[..., bytes],
    checkout: bool = False,
) -> list[dict[str, Any]]:
    """실제 게시할 Git 트리 객체(`tree_oid`)에서 보호 기준선 파일의 해시를 배치로 직접 수집한다."""
    declared_groups: list[tuple[str, list[str]]] = [
        ("verification_file", list(declared.get("paths") or [])),
        ("fixture", list(declared.get("fixtures") or [])),
        ("config", list(declared.get("configs") or [])),
        ("checklist", list(declared.get("checklists") or [])),
    ]

    def _declared_category(rel_posix: str) -> Optional[str]:
        for cat, pats in declared_groups:
            for pat in pats:
                if _match_pattern_skip_aware(rel_posix, pat):
                    return cat
        return None

    raw_tree = git_bytes(repo, "ls-tree", "-r", "-l", "-z", tree_oid)
    items_by_path: dict[str, dict[str, Any]] = {}
    selected: list[tuple[str, str, str, Optional[int]]] = []
    pre_total_bytes = 0
    for rec in raw_tree.split(b"\0"):
        if not rec:
            continue
        head, sep, path_bytes = rec.partition(b"\t")
        if not sep:
            continue
        meta_parts = head.decode("ascii", "replace").split()
        if len(meta_parts) < 3:
            continue
        mode, obj_type, blob_oid = meta_parts[0], meta_parts[1], meta_parts[2]
        size_hint = int(meta_parts[3]) if len(meta_parts) >= 4 and meta_parts[3].isdigit() else None
        rel_posix = path_bytes.decode("utf-8", "surrogateescape").replace("\\", "/")
        if _is_secret_path(rel_posix):
            continue
        in_skip = any(seg in _SKIP_DIRS for seg in PurePosixPath(rel_posix).parts[:-1])
        cat = _declared_category(rel_posix) if in_skip else (_declared_category(rel_posix) or classify_workspace_path(rel_posix))
        if cat is None:
            continue
        if mode == "120000":
            raise BaselineCollectionError(
                "symlink_rejected",
                f"Protected verification baseline path '{rel_posix}' in Git tree must not be a symlink",
            )
        if obj_type != "blob":
            continue
        if len(selected) >= MAX_FILES:
            raise BaselineCollectionError(
                "too_many_files",
                f"Protected verification baseline in Git tree exceeded file limit ({MAX_FILES})",
            )
        if size_hint is not None:
            if pre_total_bytes + size_hint > MAX_TOTAL_BYTES:
                raise BaselineCollectionError(
                    "total_bytes_exceeded",
                    f"Protected verification baseline in Git tree exceeded total byte limit ({MAX_TOTAL_BYTES})",
                )
            pre_total_bytes += size_hint
        selected.append((rel_posix, cat, blob_oid, size_hint))

    # 필요한 blob 전체를 단일 `git cat-file --batch` 호출로 읽어 파일당 서브프로세스 생성을 없앤다
    blob_map: dict[str, bytes] = {}
    checkout_hashes = _checkout_hashes(
        repo, tree_oid, [rel for rel, *_ in selected], git_bytes=git_bytes,
    ) if checkout else {}
    if selected and not checkout:
        unique_oids = list(dict.fromkeys(oid for _, _, oid, _ in selected))
        query = b"\n".join(oid.encode("ascii") for oid in unique_oids) + b"\n"
        try:
            raw_batch = git_bytes(repo, "cat-file", "--batch", stdin_bytes=query)
        except TypeError:
            # `stdin_bytes` 를 받지 않는 테스트 스텁과의 호환 폴백
            for oid in unique_oids:
                blob_map[oid] = git_bytes(repo, "cat-file", "blob", oid)
        else:
            pos = 0
            raw_len = len(raw_batch)
            for oid in unique_oids:
                nl = raw_batch.find(b"\n", pos)
                if nl < 0:
                    raise BaselineCollectionError(
                        "git_tree_read_error",
                        "Incomplete Git blob batch header while reading verification baseline tree",
                    )
                header = raw_batch[pos:nl].decode("ascii", "replace").split()
                if len(header) != 3 or header[1] != "blob" or not header[2].isdigit():
                    raise BaselineCollectionError(
                        "git_tree_read_error",
                        f"Unexpected Git blob batch entry for '{oid}'",
                    )
                bsize = int(header[2])
                if bsize > MAX_TOTAL_BYTES:
                    raise BaselineCollectionError(
                        "total_bytes_exceeded",
                        f"Protected verification baseline blob '{oid}' exceeded total byte limit ({MAX_TOTAL_BYTES})",
                    )
                start = nl + 1
                end = start + bsize
                if end > raw_len:
                    raise BaselineCollectionError(
                        "git_tree_read_error",
                        "Truncated Git blob payload while reading verification baseline tree",
                    )
                blob_map[oid] = raw_batch[start:end]
                pos = end + 1

    total_bytes = 0
    for rel_posix, cat, blob_oid, _ in selected:
        if checkout:
            digest, size = checkout_hashes[rel_posix]
        else:
            blob = blob_map[blob_oid]
            size = len(blob)
            digest = _bytes_sha256(blob)
        if total_bytes + size > MAX_TOTAL_BYTES:
            raise BaselineCollectionError(
                "total_bytes_exceeded",
                f"Protected verification baseline in Git tree exceeded total byte limit ({MAX_TOTAL_BYTES})",
            )
        total_bytes += size
        items_by_path[rel_posix] = {
            "kind": "workspace_file",
            "category": cat,
            "path": rel_posix,
            "sha256": digest,
            "size": size,
        }

    for cat, pats in declared_groups:
        for pat in pats:
            if _is_glob(pat) or pat in items_by_path or _is_secret_path(pat):
                continue
            items_by_path[pat] = {
                "kind": "workspace_file",
                "category": cat,
                "path": pat,
                "sha256": "absent",
                "size": 0,
            }
    return [items_by_path[k] for k in sorted(items_by_path)]


def _lstat_regular_or_absent(path: Path, *, label: str, error_reason: str) -> Optional[os.stat_result]:
    """정상 부재(FileNotFoundError)와 파일시스템 접근 오류(OSError) · 심볼릭 링크를 구분한다."""
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise BaselineCollectionError(error_reason, f"Could not inspect {label}: {exc}") from None
    if stat.S_ISLNK(st.st_mode) or (hasattr(path, "is_junction") and path.is_junction()):
        raise BaselineCollectionError("symlink_rejected", f"Protected {label} must not be a symlink")
    if not stat.S_ISREG(st.st_mode):
        raise BaselineCollectionError(error_reason, f"Protected {label} is not a regular file")
    return st


def _read_registry_asset(registry_dir: Path, folder: str, filename: str) -> tuple[str, int]:
    target = safepath.child(registry_dir / folder, filename)
    if target is None:
        return "absent", 0
    if _lstat_regular_or_absent(target, label=f"{folder}/{filename}", error_reason="unreadable_asset") is None:
        return "absent", 0
    sha, size, _ = _read_file_meta(target)
    return sha, size


def _capture_external_items(
    structure: dict[str, Any],
    *,
    declared: Mapping[str, list[str]],
    registry_dir: Path,
    data_root: Path,
    evaluator_prefix: str = "team:node/",
) -> list[dict[str, Any]]:
    """Repository Eval · Skill 검증 기준 · 평가자 노드 정의 · 가드레일을 해시한다."""
    items: list[dict[str, Any]] = []
    graph = structure.get("graph") if isinstance(structure.get("graph"), dict) else {}
    nodes = {
        n["id"]: n for n in (graph.get("nodes") or [])
        if isinstance(n, dict) and isinstance(n.get("id"), str)
    }
    edges = [e for e in (graph.get("edges") or []) if isinstance(e, dict)]
    eval_nodes = evaluator_node_ids(structure)

    # 1) Eval 정의 (선언 + 노드 부착 + 스냅샷)
    eval_ids: set[str] = set(declared.get("evals") or [])
    bundle_evals: dict[str, dict[str, Any]] = {}
    for node in nodes.values():
        for field_name in ("evals", "agent_evals"):
            for eid in node.get(field_name) or []:
                if isinstance(eid, str) and eid.strip():
                    eval_ids.add(eid.strip())
        ctx = node.get("repository_context") if isinstance(node.get("repository_context"), dict) else {}
        for ev in ctx.get("evals") or []:
            if not isinstance(ev, dict) or not isinstance(ev.get("id"), str):
                continue
            eid = ev["id"]
            if "/" in eid:
                bundle_evals[eid] = ev
            else:
                eval_ids.add(eid)

    for eid in sorted(eval_ids):
        target = safepath.child(registry_dir / "evals", eid + ".json")
        if (target is None
                or _lstat_regular_or_absent(target, label=f"eval '{eid}'", error_reason="unreadable_eval") is None):
            items.append({
                "kind": "eval",
                "category": "eval",
                "id": eid,
                "path": f"registry/evals/{eid}.json",
                "sha256": "absent",
                "version": 0,
            })
            continue
        try:
            raw = target.read_bytes()
            doc = json.loads(raw.decode("utf-8"))
            if isinstance(doc, dict):
                sha = _digest(doc)
                ver = doc.get("version") if type(doc.get("version")) is int else 0
                field_hashes = {
                    k: _digest(doc[k]) for k in ("criteria", "checks", "reference", "kind", "version")
                    if k in doc
                }
            else:
                sha, ver, field_hashes = _bytes_sha256(raw), 0, {}
        except (OSError, UnicodeError, ValueError) as exc:
            raise BaselineCollectionError(
                "unreadable_eval",
                f"Could not read protected eval definition '{eid}': {exc}",
            ) from None
        entry: dict[str, Any] = {
            "kind": "eval",
            "category": "eval",
            "id": eid,
            "path": f"registry/evals/{eid}.json",
            "sha256": sha,
            "version": ver,
        }
        if field_hashes:
            entry["field_hashes"] = field_hashes
        items.append(entry)

    for bid in sorted(bundle_evals):
        ev = bundle_evals[bid]
        items.append({
            "kind": "eval",
            "category": "eval",
            "id": bid,
            "path": f"bundle:{bid}",
            "sha256": str(ev.get("definition_hash") or "absent"),
            "version": ev.get("version") if type(ev.get("version")) is int else 0,
        })

    # 2) 평가자(또는 전체 팀)에 붙은 Skill 체크리스트(`checks` · 번들 스킬 포함)
    skill_holder_ids = eval_nodes if eval_nodes else list(nodes.keys())
    skill_files: set[str] = set()
    bundle_skills: dict[str, dict[str, Any]] = {}
    for nid in skill_holder_ids:
        node = nodes.get(nid) or {}
        for field_name in ("skills", "agent_skills"):
            for sf in node.get(field_name) or []:
                if isinstance(sf, str) and sf.strip():
                    skill_files.add(sf.strip())
        ctx = node.get("repository_context") if isinstance(node.get("repository_context"), dict) else {}
        for sk in ctx.get("skills") or []:
            if not isinstance(sk, dict) or not isinstance(sk.get("id"), str):
                continue
            sid = sk["id"].strip()
            if not sid:
                continue
            if "/" in sid:
                bundle_skills[sid] = sk
            else:
                skill_files.add(sid)

    for sf in sorted(skill_files):
        target = safepath.child(registry_dir / "skills", sf)
        if (target is None
                or _lstat_regular_or_absent(target, label=f"skill '{sf}'", error_reason="unreadable_skill") is None):
            items.append({
                "kind": "skill_checks",
                "category": "checklist",
                "id": sf,
                "path": f"registry/skills/{sf}",
                "sha256": "absent",
            })
            continue
        sha, size, line_count = _read_file_meta(target)
        entry = {
            "kind": "skill_checks",
            "category": "checklist",
            "id": sf,
            "path": f"registry/skills/{sf}",
            "sha256": sha,
            "size": size,
        }
        if line_count is not None:
            entry["line_count"] = line_count
        items.append(entry)

    for bsid in sorted(bundle_skills):
        sk = bundle_skills[bsid]
        body = sk.get("body") if isinstance(sk.get("body"), str) else ""
        items.append({
            "kind": "skill_checks",
            "category": "checklist",
            "id": bsid,
            "path": f"bundle_skill:{bsid}",
            "sha256": str(sk.get("definition_hash") or _digest(body)),
        })

    # 3) 평가자/검증자 노드 정의 (role_prompt · role_file · soul · rubric · output_contract · output_schema · edge condition)
    for nid in sorted(eval_nodes):
        node = nodes.get(nid) or {}
        role_file = node.get("role_file") if isinstance(node.get("role_file"), str) else None
        soul = node.get("soul") if isinstance(node.get("soul"), str) and node.get("soul").strip() else None
        rubric = node.get("rubric") if isinstance(node.get("rubric"), str) else None
        role_file_sha = _read_registry_asset(registry_dir, "prompts", role_file)[0] if role_file else None
        soul_sha = _read_registry_asset(registry_dir, "souls", soul)[0] if soul else None
        rubric_sha = _read_registry_asset(registry_dir, "rubrics", rubric)[0] if rubric else None
        conds = sorted(
            f"{e.get('from')}->{e.get('to')}:{e.get('condition')}"
            for e in edges
            if e.get("from") == nid and e.get("condition") is not None
        )
        field_hashes = {
            "role_prompt": _digest(node.get("role_prompt") or ""),
            "role_file": _digest({"name": role_file, "sha256": role_file_sha}),
            "rubric": _digest({"name": rubric, "sha256": rubric_sha}),
            "output_contract": _digest(node.get("output_contract") or "prose"),
            "output_schema": _digest(node.get("output_schema")),
            "edge_conditions": _digest(conds),
        }
        if soul is not None:
            field_hashes["soul"] = _digest({"name": soul, "sha256": soul_sha})
        items.append({
            "kind": "evaluator_node",
            "category": "evaluator",
            "id": nid,
            "path": f"{evaluator_prefix}{nid}",
            "sha256": _digest(field_hashes),
            "field_hashes": field_hashes,
        })

    # 4) 저장소 밖 가드레일 설정(`config/guardrails.json`)
    guardrails_path = data_root / "config" / "guardrails.json"
    if _lstat_regular_or_absent(guardrails_path, label="config/guardrails.json", error_reason="unreadable_guardrails") is not None:
        g_sha, g_size, g_lines = _read_file_meta(guardrails_path)
        g_entry: dict[str, Any] = {
            "kind": "guardrails",
            "category": "config",
            "path": "config/guardrails.json",
            "sha256": g_sha,
            "size": g_size,
        }
        if g_lines is not None:
            g_entry["line_count"] = g_lines
        items.append(g_entry)
    else:
        items.append({
            "kind": "guardrails",
            "category": "config",
            "path": "config/guardrails.json",
            "sha256": "absent",
            "size": 0,
        })

    return items


def _item_key(item: Mapping[str, Any]) -> tuple[str, str, str]:
    return (
        str(item.get("kind") or ""),
        str(item.get("worktree_node") or ""),
        str(item.get("path") or item.get("id") or ""),
    )


def _canonical_item_for_hash(item: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "kind": str(item.get("kind") or ""),
        "category": str(item.get("category") or ""),
        "path": str(item.get("path") or ""),
        "sha256": str(item.get("sha256") or ""),
    }
    if item.get("id") is not None:
        out["id"] = str(item["id"])
    if item.get("version") is not None:
        out["version"] = item["version"]
    if item.get("worktree_node") is not None:
        out["worktree_node"] = str(item["worktree_node"])
    if item.get("initially_ignored") is True:
        out["initially_ignored"] = True
    return out


def _initially_ignored(items: list[dict[str, Any]]) -> dict[str, str]:
    """게시 예외는 활성 해시에 포함된 최초 무시 파일에서만 복원한다."""
    return {
        it["path"]: it["sha256"] for it in items
        if it.get("kind") == "workspace_file" and it.get("initially_ignored") is True
        and isinstance(it.get("path"), str) and isinstance(it.get("sha256"), str)
        and _HEX.fullmatch(it["sha256"])
    }


def baseline_hash_of(items: list[dict[str, Any]]) -> str:
    """기준선 항목 목록의 결정론적 SHA-256 해시."""
    canonical = sorted(
        (_canonical_item_for_hash(item) for item in items if isinstance(item, Mapping)),
        key=lambda entry: (entry["kind"], entry.get("worktree_node", ""), entry["path"], entry.get("id", "")),
    )
    return _digest(canonical)


def capture_snapshot(
    structure: dict[str, Any],
    *,
    workspace: Optional[Path] = None,
    registry_dir: Optional[Path] = None,
    data_root: Optional[Path] = None,
    evaluator_prefix: str = "team:node/",
) -> dict[str, Any]:
    """팀 기준선 전체(워크스페이스 + 평가/스킬/평가자/가드레일)의 스냅샷을 뜬다."""
    reg = Path(registry_dir) if registry_dir is not None else storage.registry_dir()
    root = Path(data_root) if data_root is not None else storage.root()
    decl = declared_spec(structure)
    ws_items = capture_workspace_items(workspace, decl) if workspace is not None else []
    ext_items = _capture_external_items(
        structure, declared=decl, registry_dir=reg, data_root=root, evaluator_prefix=evaluator_prefix,
    )
    items = sorted([*ws_items, *ext_items], key=_item_key)
    return {
        "items": items,
        "baseline_hash": baseline_hash_of(items),
    }


def diff_items(old_items: list[dict[str, Any]], new_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """두 기준선 항목 목록의 메타데이터 전용 변경 목록을 만든다(원문·비밀·절대경로 제외)."""
    def _safe_item(it: Mapping[str, Any]) -> bool:
        if it.get("kind") in ("workspace_file", "worktree_file"):
            p = str(it.get("path") or "")
            if not p or _is_secret_path(p):
                return False
        return True

    old_map = {_item_key(it): it for it in old_items if isinstance(it, Mapping) and _safe_item(it)}
    new_map = {_item_key(it): it for it in new_items if isinstance(it, Mapping) and _safe_item(it)}
    changes: list[dict[str, Any]] = []

    for key in sorted(set(old_map) | set(new_map)):
        before = old_map.get(key)
        after = new_map.get(key)
        if before is None and after is not None:
            if after.get("sha256") == "absent" and after.get("kind") != "worktree_file":
                continue
            is_wt_del = after.get("kind") == "worktree_file" and after.get("sha256") == "absent"
            entry: dict[str, Any] = {
                "kind": after.get("kind", ""),
                "category": after.get("category", "verification_file"),
                "path": after.get("path") or after.get("id") or "",
                "status": "deleted" if is_wt_del else "added",
                "old_hash": "workspace" if is_wt_del else "absent",
                "new_hash": str(after.get("sha256") or ""),
            }
            if after.get("worktree_node"):
                entry["worktree_node"] = str(after["worktree_node"])
            if after.get("line_count") is not None:
                entry["new_lines"] = after["line_count"]
            if after.get("version") is not None:
                entry["new_version"] = after["version"]
            changes.append(entry)
        elif before is not None and after is None:
            if before.get("sha256") == "absent" and before.get("kind") != "worktree_file":
                continue
            entry = {
                "kind": before.get("kind", ""),
                "category": before.get("category", "verification_file"),
                "path": before.get("path") or before.get("id") or "",
                "status": "deleted",
                "old_hash": str(before.get("sha256") or ""),
                "new_hash": "absent",
            }
            if before.get("worktree_node"):
                entry["worktree_node"] = str(before["worktree_node"])
            if before.get("line_count") is not None:
                entry["old_lines"] = before["line_count"]
            if before.get("version") is not None:
                entry["old_version"] = before["version"]
            changes.append(entry)
        elif before is not None and after is not None:
            old_sha = str(before.get("sha256") or "")
            new_sha = str(after.get("sha256") or "")
            old_ver = before.get("version")
            new_ver = after.get("version")
            if old_sha == new_sha and old_ver == new_ver:
                continue
            status = "added" if old_sha == "absent" else "deleted" if new_sha == "absent" else "modified"
            entry = {
                "kind": after.get("kind", before.get("kind", "")),
                "category": after.get("category", before.get("category", "verification_file")),
                "path": after.get("path") or after.get("id") or before.get("path") or "",
                "status": status,
                "old_hash": old_sha,
                "new_hash": new_sha,
            }
            if after.get("worktree_node") or before.get("worktree_node"):
                entry["worktree_node"] = str(after.get("worktree_node") or before.get("worktree_node"))
            if before.get("line_count") is not None:
                entry["old_lines"] = before["line_count"]
            if after.get("line_count") is not None:
                entry["new_lines"] = after["line_count"]
            if old_ver is not None:
                entry["old_version"] = old_ver
            if new_ver is not None:
                entry["new_version"] = new_ver
            old_fields = before.get("field_hashes") if isinstance(before.get("field_hashes"), dict) else {}
            new_fields = after.get("field_hashes") if isinstance(after.get("field_hashes"), dict) else {}
            if old_fields or new_fields:
                changed_fields = sorted(
                    fk for fk in (set(old_fields) | set(new_fields))
                    if old_fields.get(fk) != new_fields.get(fk)
                )
                if changed_fields:
                    entry["changed_fields"] = changed_fields
            changes.append(entry)

    return changes


# ── 독립 승인 저장소 (`config/verification-baseline-approvals/`) ──────────────────────────
# `hard_stop_approvals.py` 와 같은 파일 잠금 · 바인딩 · 브라우저 세션 전용 결정 · 만료 · 대체(supersede) 규약을 따른다.
# 하드 스톱 승인(`hsa_`)과는 별도 저장소 · 별도 접두(`vba_`) · 별도 대상 스키마를 쓴다.

def _approvals_dir(data_root: Optional[Path] = None) -> Path:
    root = Path(data_root) if data_root is not None else storage.root()
    return root / "config" / "verification-baseline-approvals"


def _validate_subject(value: Any) -> tuple[dict[str, str], dict[str, str]]:
    """승인 대상의 신원(target: root_run_id 단위)과 바인딩 사본(bound)을 검증한다."""
    if not isinstance(value, dict):
        raise ApprovalError("invalid_subject", "Invalid verification baseline approval subject", 400)
    keys = set(value)
    if keys == {"kind", "root_run_id", "run_id", "team_id"}:
        team_id = value["team_id"]
    elif keys == {"kind", "root_run_id", "run_id", "squad_id"}:
        # 개명(#977) 이전 승인 기록/입력 호환
        team_id = value["squad_id"]
    else:
        raise ApprovalError("invalid_subject", "Invalid verification baseline approval subject", 400)
    if value.get("kind") != APPROVAL_KIND:
        raise ApprovalError("invalid_subject", "Invalid verification baseline approval subject", 400)
    root_run_id = value["root_run_id"]
    run_id = value["run_id"]
    if not (isinstance(root_run_id, str) and _SAFE_IDENT.fullmatch(root_run_id)
            and isinstance(run_id, str) and _SAFE_IDENT.fullmatch(run_id)
            and isinstance(team_id, str) and 1 <= len(team_id) <= 128):
        raise ApprovalError("invalid_subject", "Invalid verification baseline approval subject", 400)
    bound = {
        "kind": APPROVAL_KIND,
        "root_run_id": root_run_id,
        "run_id": run_id,
        "team_id": team_id,
    }
    target = {"kind": APPROVAL_KIND, "root_run_id": root_run_id}
    return target, bound


def _validate_changes(changes: Any) -> tuple[list[dict[str, Any]], str]:
    if not isinstance(changes, list) or not changes or not all(isinstance(c, dict) for c in changes):
        raise ApprovalError("invalid_changes", "Baseline changes are required", 400)
    try:
        normalized = sorted(
            copy.deepcopy(changes),
            key=lambda item: (str(item.get("kind") or ""), str(item.get("path") or ""), _dump(item)),
        )
        return normalized, _digest(normalized)
    except (TypeError, ValueError, RecursionError):
        raise ApprovalError("invalid_changes", "Invalid baseline changes", 400) from None


def _binding_for(
    subject: dict[str, Any],
    *,
    old_baseline_version: int,
    old_baseline_hash: str,
    new_baseline_hash: str,
    changes: list[dict[str, Any]],
    attempt: int = 1,
) -> tuple[dict[str, str], dict[str, str], list[dict[str, Any]], str, str, str]:
    target, bound = _validate_subject(subject)
    if type(old_baseline_version) is not int or old_baseline_version < 1:
        raise ApprovalError("invalid_version", "Invalid baseline version", 400)
    if type(attempt) is not int or attempt < 1:
        raise ApprovalError("invalid_attempt", "Invalid approval attempt", 400)
    if not (isinstance(old_baseline_hash, str) and _HEX.fullmatch(old_baseline_hash)):
        raise ApprovalError("invalid_hash", "Invalid old baseline hash", 400)
    if not (isinstance(new_baseline_hash, str) and _HEX.fullmatch(new_baseline_hash)):
        raise ApprovalError("invalid_hash", "Invalid new baseline hash", 400)
    if old_baseline_hash == new_baseline_hash:
        raise ApprovalError("no_change", "Baseline hash did not change", 400)
    normalized, changes_hash = _validate_changes(changes)
    # base_binding 은 과제 계보(root_run_id) + 기준선 판(old_baseline_version) + 두 해시(old -> new) + 변경 해시에 묶인다.
    # attempt 를 포함한 binding 으로 만료·무효화 뒤 새 요청은 새 id 를 받고, 거절된 판은 동일 attempt 로 유지된다.
    base_payload = {
        "target": target,
        "old_baseline_version": old_baseline_version,
        "old_baseline_hash": old_baseline_hash,
        "new_baseline_hash": new_baseline_hash,
        "changes_hash": changes_hash,
    }
    base_binding = _digest(base_payload)
    binding = _digest({**base_payload, "attempt": attempt})
    return target, bound, normalized, changes_hash, base_binding, binding


def _target_paths(target: dict[str, str], *, data_root: Optional[Path] = None) -> tuple[Path, Path]:
    key = _digest(target)
    folder = _approvals_dir(data_root)
    return folder / (key + ".current.json"), folder / (key + ".lock")


def _load_json(path: Path) -> dict[str, Any]:
    try:
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError("symlink")
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError
        return doc
    except FileNotFoundError:
        raise ApprovalError("not_found", "Verification baseline approval not found", 404) from None
    except (OSError, UnicodeError, ValueError, RecursionError):
        raise ApprovalError("unreadable", "Verification baseline approval storage is unavailable") from None


def _approval_mac(doc: Mapping[str, Any], *, data_root: Optional[Path], create: bool = False) -> str:
    """서명 자체만 빼고 상태·만료·소비 정보와 계보를 포함한 기록 전체를 인증한다."""
    body = dict(doc)
    if isinstance(body.get("decision"), dict):
        body["decision"] = {k: v for k, v in body["decision"].items() if k != "mac"}
    else:
        body.pop("mac", None)
    payload = _dump({"purpose": "verification-approval-v2", "record": body})
    try:
        return signing.mac(data_root or storage.root(), payload.encode("utf-8"), create=create)
    except signing.KeyUnavailable as exc:
        raise ApprovalError("signing_key_unavailable", str(exc), 503) from None


def _seal_approval(doc: dict[str, Any], *, data_root: Optional[Path]) -> None:
    # 사람의 결정 이후에는 decision.mac 하나만 남기고 상태가 바뀔 때마다 다시 서명한다.
    doc.pop("mac", None)
    proof = doc.get("decision", doc)
    proof["mac"] = _approval_mac(doc, data_root=data_root, create=doc["state"] == "pending")


def _valid_decision(doc: dict[str, Any], *, data_root: Optional[Path] = None) -> bool:
    dec = doc.get("decision")
    if not isinstance(dec, dict) or dec.get("by") != "session":
        return False
    sess = dec.get("session")
    if not isinstance(sess, str) or not sess.strip():
        return False
    at = dec.get("at")
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at):
        return False
    created = doc.get("created_at")
    if isinstance(created, (int, float)) and not isinstance(created, bool) and at < created - 1.0:
        return False
    if at >= doc["expires_at"]:
        return False
    mac = dec.get("mac")
    return (isinstance(mac, str) and bool(_HEX.fullmatch(mac))
            and hmac.compare_digest(mac, _approval_mac(doc, data_root=data_root)))


def _record(
    approval_id: str, *, data_root: Optional[Path] = None, inspect_unsigned: bool = False,
) -> tuple[Path, dict[str, Any]]:
    if not isinstance(approval_id, str) or not _ID.fullmatch(approval_id):
        raise ApprovalError("not_found", "Verification baseline approval not found", 404)
    path = _approvals_dir(data_root) / (approval_id + ".json")
    doc = _load_json(path)
    try:
        attempt = doc.get("attempt", 1)
        _, _, _, changes_hash, _, binding = _binding_for(
            doc["subject"],
            old_baseline_version=doc["old_baseline_version"],
            old_baseline_hash=doc["old_baseline_hash"],
            new_baseline_hash=doc["new_baseline_hash"],
            changes=doc["changes"],
            attempt=attempt,
        )
        if (doc.get("schema") != SCHEMA
                or doc.get("kind") != APPROVAL_KIND
                or doc.get("id") != approval_id
                or doc.get("binding") != binding
                or approval_id != APPROVAL_PREFIX + binding
                or doc.get("changes_hash") != changes_hash
                or doc.get("state") not in {"pending", "approved", "rejected", "consumed", "invalidated"}
                or isinstance(doc.get("expires_at"), bool)
                or not isinstance(doc.get("expires_at"), (int, float))
                or not math.isfinite(doc["expires_at"])):
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise ApprovalError("unreadable", "Verification baseline approval storage is unavailable") from None

    decided = doc["state"] in {"approved", "rejected", "consumed"} or "decision" in doc
    proof = doc.get("decision") if decided else doc
    if doc.get("auth_version") != 2 or not isinstance(proof, dict) or not proof.get("mac"):
        message = "Approval lacks a current signature. Start a new run and request a fresh approval."
        if inspect_unsigned:
            # 구형 기록의 조회는 승인이나 소비 복구를 일으키지 않는다.
            return path, {
                "id": approval_id, "state": "unverified", "reason": "unsigned_approval", "message": message,
                "subject": doc["subject"], "old_baseline_hash": doc["old_baseline_hash"],
                "new_baseline_hash": doc["new_baseline_hash"],
            }
        raise ApprovalError("unsigned_approval", message)
    try:
        if decided:
            valid = _valid_decision(doc, data_root=data_root)
        else:
            mac = proof["mac"]
            valid = (isinstance(mac, str) and bool(_HEX.fullmatch(mac))
                     and hmac.compare_digest(mac, _approval_mac(doc, data_root=data_root)))
    except ApprovalError:
        raise
    except (TypeError, ValueError, OverflowError, RecursionError):
        valid = False
    if not valid:
        raise ApprovalError("invalid_approval_signature", "Approval could not be authenticated. Start a new run.")
    return path, doc


def _read_current_meta(current_path: Path) -> dict[str, Any]:
    if not current_path.exists():
        return {"id": None, "attempts": {}, "committing": None}
    doc = _load_json(current_path)
    attempts = doc.get("attempts")
    committing = doc.get("committing")
    return {
        "id": doc.get("id") if isinstance(doc.get("id"), str) else None,
        "attempts": {str(k): int(v) for k, v in attempts.items() if isinstance(v, int) and not isinstance(v, bool) and v >= 1}
        if isinstance(attempts, dict) else {},
        "committing": copy.deepcopy(committing) if isinstance(committing, dict) else None,
    }


def _sidecar_persisted_adoption(
    run_dir: Path, *, intent: dict[str, Any], data_root: Optional[Path],
) -> bool:
    """복구 시에도 승인 id·계보·소비 실행이 모두 같은 서명된 채택만 인정한다."""
    try:
        sidecar = load_sidecar_strict(run_dir, data_root=data_root)
    except BaselineIntegrityError as exc:
        if exc.reason == "signing_key_unavailable":
            raise ApprovalError(exc.reason, str(exc), 503) from None
        return False
    if sidecar is None or sidecar["root_run_id"] != intent["root_run_id"]:
        return False
    return any(
        entry["approval_id"] == intent["approval_id"]
        and entry["baseline_hash"] == intent["target_hash"]
        and entry["version"] == intent["target_version"]
        and entry["consumed_by_run_id"] == intent["consumed_by_run_id"]
        for entry in sidecar["history"][1:]
    )


def _write_consumed_locked(
    *,
    path: Path,
    doc: dict[str, Any],
    current_path: Path,
    attempts: dict[str, int],
    consumed_by_run_id: str,
    root_run_id: str,
    old_baseline_version: int,
    old_baseline_hash: str,
    new_baseline_hash: str,
    data_root: Path,
    reconciled: bool = False,
) -> dict[str, Any]:
    if (doc["subject"]["root_run_id"] != root_run_id
            or doc["state"] != "approved"
            or doc["old_baseline_version"] != old_baseline_version
            or doc["old_baseline_hash"] != old_baseline_hash
            or doc["new_baseline_hash"] != new_baseline_hash):
        raise ApprovalError("stale", "Approval does not match the requested run and baseline")
    wall = time.time()
    consumed = {
        **doc,
        "decision": dict(doc["decision"]),
        "state": "consumed",
        "consumed_at": wall,
        "consumed_by_run_id": str(consumed_by_run_id or root_run_id),
        "adopted_baseline_version": old_baseline_version + 1,
        **({"reconciled": True} if reconciled else {}),
    }
    _seal_approval(consumed, data_root=data_root)
    atomic_io.write_json(path, consumed, mode=0o600)
    atomic_io.write_json(current_path, {"id": None, "attempts": attempts}, mode=0o600)
    audit.record(
        "verification_baseline_adopted",
        "Verification baseline approval consumed and adopted",
        actor=audit.actor(doc.get("decision")),
        decision="adopted",
        detail={
            "approval_id": doc["id"],
            "root_run_id": root_run_id,
            "consumed_by_run_id": consumed["consumed_by_run_id"],
            "old_baseline_version": old_baseline_version,
            "new_baseline_version": old_baseline_version + 1,
            "old_baseline_hash": old_baseline_hash,
            "new_baseline_hash": new_baseline_hash,
            **({"reconciled": True} if reconciled else {}),
        },
        data_root=data_root,
    )
    return consumed


def _reconcile_committing_locked(
    current_path: Path,
    cur: dict[str, Any],
    *,
    data_root: Optional[Path] = None,
) -> dict[str, Any]:
    """sidecar 저장과 승인 `consumed` 기록 사이에서 중단된 채택 의도를 전방 확정 또는 롤백한다."""
    intent = cur.get("committing")
    if not isinstance(intent, dict):
        return cur
    attempts = dict(cur.get("attempts") or {})
    approval_id = intent.get("approval_id")
    run_dir_raw = intent.get("run_dir")
    target_version = intent.get("target_version")
    target_hash = intent.get("target_hash")
    consumed_by = intent.get("consumed_by_run_id")
    root_run_id = intent.get("root_run_id")
    target = {"kind": APPROVAL_KIND, "root_run_id": root_run_id}
    persisted = (
        isinstance(root_run_id, str) and _SAFE_IDENT.fullmatch(root_run_id)
        and _target_paths(target, data_root=data_root)[0] == current_path
        and isinstance(approval_id, str) and _ID.fullmatch(approval_id) and approval_id == cur.get("id")
        and isinstance(consumed_by, str) and _SAFE_IDENT.fullmatch(consumed_by)
        and isinstance(run_dir_raw, str) and run_dir_raw and "\0" not in run_dir_raw
        and type(target_version) is int and target_version >= 2
        and isinstance(target_hash, str) and _HEX.fullmatch(target_hash)
        and _sidecar_persisted_adoption(Path(run_dir_raw), intent=intent, data_root=data_root)
    )
    if persisted:
        path, doc = _record(approval_id, data_root=data_root)
        if (doc["subject"]["root_run_id"] != root_run_id
                or doc["old_baseline_version"] + 1 != target_version
                or doc["new_baseline_hash"] != target_hash):
            raise ApprovalError("stale", "Approval does not match the committed run and baseline")
        if doc["state"] == "approved":
            _write_consumed_locked(
                path=path, doc=doc, current_path=current_path, attempts=attempts,
                consumed_by_run_id=consumed_by, root_run_id=root_run_id,
                old_baseline_version=doc["old_baseline_version"],
                old_baseline_hash=doc["old_baseline_hash"], new_baseline_hash=target_hash,
                data_root=data_root or storage.root(), reconciled=True,
            )
        else:
            atomic_io.write_json(current_path, {"id": None, "attempts": attempts}, mode=0o600)
        return {"id": None, "attempts": attempts, "committing": None}
    # sidecar 가 새 버전을 영속화하기 전에 중단됨 -> 의도 표지만 지우고 승인은 `approved` 상태로 보존한다
    cleaned_id = cur.get("id")
    atomic_io.write_json(current_path, {"id": cleaned_id, "attempts": attempts}, mode=0o600)
    return {"id": cleaned_id, "attempts": attempts, "committing": None}


def _reconcile_target_if_committing(target: dict[str, str], *, data_root: Optional[Path] = None) -> None:
    current_path, lock_path = _target_paths(target, data_root=data_root)
    if not current_path.exists():
        return
    try:
        quick = _read_current_meta(current_path)
    except ApprovalError:
        return
    if not isinstance(quick.get("committing"), dict):
        return
    with filelock.exclusive(lock_path):
        cur = _read_current_meta(current_path)
        _reconcile_committing_locked(current_path, cur, data_root=data_root)


def _is_current(doc: dict[str, Any], *, data_root: Optional[Path] = None) -> bool:
    target, _ = _validate_subject(doc["subject"])
    current_path, _ = _target_paths(target, data_root=data_root)
    return _load_json(current_path).get("id") == doc["id"]


def _view(doc: dict[str, Any], *, data_root: Optional[Path] = None) -> dict[str, Any]:
    out = copy.deepcopy(doc)
    if doc["state"] in {"consumed", "invalidated"}:
        return out
    try:
        current_ok = _is_current(doc, data_root=data_root)
    except ApprovalError:
        current_ok = False
    if not current_ok:
        out["state"] = "superseded"
    elif doc["state"] in {"pending", "approved"} and time.time() >= doc["expires_at"]:
        out["state"] = "expired"
    return out


def request_approval(
    subject: dict[str, Any],
    *,
    old_baseline_hash: str,
    old_baseline_version: int,
    new_baseline_hash: str,
    changes: list[dict[str, Any]],
    timeout_sec: int = DEFAULT_APPROVAL_SECONDS,
    data_root: Optional[Path] = None,
) -> dict[str, Any]:
    """신뢰하는 런타임 검사기만 부른다. HTTP 에서 직접 승인을 만들지 않는다."""
    target, bound, normalized, changes_hash, base_binding, _ = _binding_for(
        subject,
        old_baseline_version=old_baseline_version,
        old_baseline_hash=old_baseline_hash,
        new_baseline_hash=new_baseline_hash,
        changes=changes,
        attempt=1,
    )
    if isinstance(timeout_sec, bool) or not isinstance(timeout_sec, int) or not 1 <= timeout_sec <= MAX_APPROVAL_SECONDS:
        raise ApprovalError("invalid_expiry", "Approval expiry must be between 1 and 86400 seconds", 400)
    folder = _approvals_dir(data_root)
    private_directory(folder)
    current_path, lock_path = _target_paths(target, data_root=data_root)
    with filelock.exclusive(lock_path):
        cur_meta = _reconcile_committing_locked(current_path, _read_current_meta(current_path), data_root=data_root)
        attempts = dict(cur_meta["attempts"])
        attempt = attempts.get(base_binding, 1)
        _, _, _, _, _, binding = _binding_for(
            subject,
            old_baseline_version=old_baseline_version,
            old_baseline_hash=old_baseline_hash,
            new_baseline_hash=new_baseline_hash,
            changes=changes,
            attempt=attempt,
        )
        ident = APPROVAL_PREFIX + binding
        path = folder / (ident + ".json")
        if path.exists():
            _, doc = _record(ident, data_root=data_root)
            viewed = _view(doc, data_root=data_root)
            # 대기 중 · 승인됨 · 거절됨은 그대로 유지한다(거절된 변경을 새 요청으로 되살리지 않는다).
            # 반면 만료 · 원복 무효화 · 대체 · 소비된 이전 요청은 새 attempt 번호로 새 승인을 발급할 수 있다.
            if viewed["state"] in {"pending", "approved", "rejected"}:
                return viewed
            attempt += 1
            _, _, _, _, _, binding = _binding_for(
                subject,
                old_baseline_version=old_baseline_version,
                old_baseline_hash=old_baseline_hash,
                new_baseline_hash=new_baseline_hash,
                changes=changes,
                attempt=attempt,
            )
            ident = APPROVAL_PREFIX + binding
            path = folder / (ident + ".json")
        wall = time.time()
        doc = {
            "schema": SCHEMA,
            "auth_version": 2,
            "id": ident,
            "kind": APPROVAL_KIND,
            "subject": bound,
            "binding": binding,
            "attempt": attempt,
            "old_baseline_hash": old_baseline_hash,
            "old_baseline_version": old_baseline_version,
            "new_baseline_hash": new_baseline_hash,
            "changes": normalized,
            "changes_hash": changes_hash,
            "state": "pending",
            "created_at": wall,
            "expires_at": wall + timeout_sec,
        }
        _seal_approval(doc, data_root=data_root)
        attempts[base_binding] = attempt
        atomic_io.write_json(path, doc, mode=0o600)
        atomic_io.write_json(current_path, {"id": ident, "attempts": attempts}, mode=0o600)
        return copy.deepcopy(doc)


def get_approval(approval_id: str, *, data_root: Optional[Path] = None) -> dict[str, Any]:
    _, doc = _record(approval_id, data_root=data_root, inspect_unsigned=True)
    if doc["state"] == "unverified":
        return doc
    target, _ = _validate_subject(doc["subject"])
    _reconcile_target_if_committing(target, data_root=data_root)
    _, doc = _record(approval_id, data_root=data_root)
    return _view(doc, data_root=data_root)


def pending_approvals(*, data_root: Optional[Path] = None) -> list[dict[str, Any]]:
    folder = _approvals_dir(data_root)
    if not folder.exists():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(folder.glob(f"{APPROVAL_PREFIX}*.json")):
        try:
            doc = get_approval(path.stem, data_root=data_root)
        except ApprovalError:
            continue
        if doc["state"] == "pending":
            out.append(doc)
    return out


def decide(
    approval_id: str,
    *,
    binding: str,
    session: str,
    approve: bool = True,
    data_root: Optional[Path] = None,
) -> dict[str, Any]:
    """`require_session` 을 지난 API 가 부른다. 낡음/만료 확인과 쓰기를 같은 대상 잠금 안에서 한다."""
    if not isinstance(session, str) or not session:
        raise ApprovalError("session_required", "A browser session is required", 403)
    _, initial = _record(approval_id, data_root=data_root)
    target, _ = _validate_subject(initial["subject"])
    current_path, lock_path = _target_paths(target, data_root=data_root)
    root = Path(data_root) if data_root is not None else storage.root()
    with filelock.exclusive(lock_path):
        if current_path.exists():
            _reconcile_committing_locked(current_path, _read_current_meta(current_path), data_root=data_root)
        path, doc = _record(approval_id, data_root=data_root)
        wall = time.time()
        if doc["state"] in {"consumed", "invalidated"}:
            raise ApprovalError("stale", "The verification baseline approval is no longer active")
        if not _is_current(doc, data_root=data_root) or doc["binding"] != binding:
            raise ApprovalError("stale", "The verification baseline approval no longer matches the current request")
        if wall >= doc["expires_at"]:
            raise ApprovalError("expired", "The verification baseline approval has expired")
        state = "approved" if approve else "rejected"
        if doc["state"] == state:
            return copy.deepcopy(doc)
        if doc["state"] != "pending":
            raise ApprovalError("resolved", "The verification baseline approval is already resolved")
        proof = {"by": "session", "session": session[:8], "at": wall}
        doc = {**doc, "state": state, "decision": proof}
        _seal_approval(doc, data_root=root)
        atomic_io.write_json(path, doc, mode=0o600)
        audit.record(
            "verification_baseline_decided",
            "Verification baseline approval " + state,
            actor=audit.actor(proof),
            decision=state,
            detail={
                "approval_id": approval_id,
                "binding": binding,
                "root_run_id": doc["subject"]["root_run_id"],
                "old_baseline_version": doc["old_baseline_version"],
                "old_baseline_hash": doc["old_baseline_hash"],
                "new_baseline_hash": doc["new_baseline_hash"],
            },
            data_root=root,
        )
        return copy.deepcopy(doc)


def _matches_approved_doc(
    doc: dict[str, Any],
    *,
    root_run_id: str,
    old_baseline_hash: str,
    new_baseline_hash: str,
    old_baseline_version: Optional[int] = None,
    changes_hash: Optional[str] = None,
    data_root: Optional[Path] = None,
) -> bool:
    if (doc["subject"]["root_run_id"] != root_run_id
            or not _is_current(doc, data_root=data_root)
            or doc["old_baseline_hash"] != old_baseline_hash
            or doc["new_baseline_hash"] != new_baseline_hash
            or doc["state"] != "approved"
            or doc.get("consumed_at") is not None
            or not _valid_decision(doc, data_root=data_root)
            or time.time() >= doc["expires_at"]):
        return False
    if old_baseline_version is not None and doc["old_baseline_version"] != old_baseline_version:
        return False
    if changes_hash is not None and doc["changes_hash"] != changes_hash:
        return False
    return True


def find_approved(
    root_run_id: str,
    *,
    old_baseline_hash: str,
    new_baseline_hash: str,
    old_baseline_version: Optional[int] = None,
    changes_hash: Optional[str] = None,
    data_root: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """정확한 `(root_run_id, old_baseline_version, old_baseline_hash, new_baseline_hash, changes_hash)` 전이에 유효한 브라우저 세션 승인이 있는지 검사한다."""
    try:
        if not (isinstance(root_run_id, str) and _SAFE_IDENT.fullmatch(root_run_id)
                and isinstance(old_baseline_hash, str) and _HEX.fullmatch(old_baseline_hash)
                and isinstance(new_baseline_hash, str) and _HEX.fullmatch(new_baseline_hash)
                and old_baseline_hash != new_baseline_hash):
            return None
        target = {"kind": APPROVAL_KIND, "root_run_id": root_run_id}
        current_path, lock_path = _target_paths(target, data_root=data_root)
        if not current_path.exists():
            return None
        with filelock.exclusive(lock_path):
            cur = _reconcile_committing_locked(current_path, _read_current_meta(current_path), data_root=data_root)
            ident = cur["id"]
            if not isinstance(ident, str) or not _ID.fullmatch(ident):
                return None
            _, doc = _record(ident, data_root=data_root)
            if not _matches_approved_doc(
                doc,
                root_run_id=root_run_id,
                old_baseline_hash=old_baseline_hash,
                new_baseline_hash=new_baseline_hash,
                old_baseline_version=old_baseline_version,
                changes_hash=changes_hash,
                data_root=data_root,
            ):
                return None
            return copy.deepcopy(doc)
    except Exception:
        return None


def consume_approved(
    root_run_id: str,
    *,
    old_baseline_version: int,
    old_baseline_hash: str,
    new_baseline_hash: str,
    changes_hash: str,
    consumed_by_run_id: str,
    data_root: Optional[Path] = None,
    run_dir: Optional[Path] = None,
    before_consume: Optional[Callable[[dict[str, Any]], None]] = None,
) -> Optional[dict[str, Any]]:
    """유효한 승인을 대상 잠금 안에서 원자적으로 확인·소비한다. 소비된 승인은 재사용할 수 없다.

    `before_consume` 이 주어지면 먼저 `current.json` 에 채택 의도(`committing`)를 남긴 뒤
    콜백(sidecar 저장)을 실행하고, 성공하면 승인을 `consumed` 로 확정한다.
    콜백이 `OSError` 를 던지면 의도 표지를 지우고 예외를 그대로 전파해 승인을 보존하며,
    sidecar 저장 직후 프로세스가 강제 종료되더라도 다음 조회·재개 시 `_reconcile_committing_locked` 가
    sidecar 영속 여부를 확인해 전방 확정(`consumed`) 또는 롤백(`approved`)으로 일관성을 복구한다.
    """
    try:
        if not (isinstance(root_run_id, str) and _SAFE_IDENT.fullmatch(root_run_id)
                and type(old_baseline_version) is int and old_baseline_version >= 1
                and isinstance(old_baseline_hash, str) and _HEX.fullmatch(old_baseline_hash)
                and isinstance(new_baseline_hash, str) and _HEX.fullmatch(new_baseline_hash)
                and isinstance(changes_hash, str) and _HEX.fullmatch(changes_hash)
                and old_baseline_hash != new_baseline_hash):
            return None
        target = {"kind": APPROVAL_KIND, "root_run_id": root_run_id}
        current_path, lock_path = _target_paths(target, data_root=data_root)
        if not current_path.exists():
            return None
        root = Path(data_root) if data_root is not None else storage.root()
        with filelock.exclusive(lock_path):
            cur = _reconcile_committing_locked(current_path, _read_current_meta(current_path), data_root=data_root)
            ident = cur["id"]
            if not isinstance(ident, str) or not _ID.fullmatch(ident):
                return None
            path, doc = _record(ident, data_root=data_root)
            if not _matches_approved_doc(
                doc,
                root_run_id=root_run_id,
                old_baseline_hash=old_baseline_hash,
                new_baseline_hash=new_baseline_hash,
                old_baseline_version=old_baseline_version,
                changes_hash=changes_hash,
                data_root=data_root,
            ):
                return None
            wrote_intent = False
            if before_consume is not None:
                if run_dir is not None:
                    atomic_io.write_json(
                        current_path,
                        {
                            "id": ident,
                            "attempts": cur["attempts"],
                            "committing": {
                                "approval_id": ident,
                                "root_run_id": root_run_id,
                                "consumed_by_run_id": str(consumed_by_run_id or root_run_id),
                                "run_dir": str(Path(run_dir)),
                                "target_version": old_baseline_version + 1,
                                "target_hash": new_baseline_hash,
                            },
                        },
                        mode=0o600,
                    )
                    wrote_intent = True
                try:
                    before_consume(copy.deepcopy(doc))
                except OSError:
                    if wrote_intent:
                        try:
                            atomic_io.write_json(current_path, {"id": ident, "attempts": cur["attempts"]}, mode=0o600)
                        except OSError:
                            pass
                    raise
            consumed = _write_consumed_locked(
                path=path,
                doc=doc,
                current_path=current_path,
                attempts=dict(cur["attempts"]),
                consumed_by_run_id=str(consumed_by_run_id or root_run_id),
                root_run_id=root_run_id,
                old_baseline_version=old_baseline_version,
                old_baseline_hash=old_baseline_hash,
                new_baseline_hash=new_baseline_hash,
                data_root=root,
            )
            return copy.deepcopy(consumed)
    except OSError:
        if before_consume is not None:
            raise
        return None
    except Exception:
        return None


def invalidate_on_revert(
    root_run_id: str,
    *,
    active_version: int,
    active_hash: str,
    data_root: Optional[Path] = None,
) -> Optional[str]:
    """기준선이 원복되어 드리프트가 사라진 경우 미소비 대기/승인 요청을 원자적으로 무효화한다."""
    try:
        if not (isinstance(root_run_id, str) and _SAFE_IDENT.fullmatch(root_run_id)
                and type(active_version) is int and active_version >= 1
                and isinstance(active_hash, str) and _HEX.fullmatch(active_hash)):
            return None
        target = {"kind": APPROVAL_KIND, "root_run_id": root_run_id}
        current_path, lock_path = _target_paths(target, data_root=data_root)
        if not current_path.exists():
            return None
        root = Path(data_root) if data_root is not None else storage.root()
        with filelock.exclusive(lock_path):
            cur = _reconcile_committing_locked(current_path, _read_current_meta(current_path), data_root=data_root)
            ident = cur["id"]
            if not isinstance(ident, str) or not _ID.fullmatch(ident):
                return None
            path, doc = _record(ident, data_root=data_root)
            if (doc["subject"]["root_run_id"] != root_run_id
                    or doc["old_baseline_version"] != active_version
                    or doc["old_baseline_hash"] != active_hash
                    or doc["state"] not in {"pending", "approved"}):
                return None
            wall = time.time()
            invalidated = {
                **doc,
                "state": "invalidated",
                "invalidated_at": wall,
                "invalidation_reason": "baseline_reverted",
            }
            _seal_approval(invalidated, data_root=data_root)
            atomic_io.write_json(path, invalidated, mode=0o600)
            atomic_io.write_json(current_path, {"id": None, "attempts": cur["attempts"]}, mode=0o600)
            audit.record(
                "verification_baseline_invalidated",
                "Verification baseline approval invalidated after revert",
                actor=audit.actor(),
                decision="invalidated",
                detail={
                    "approval_id": ident,
                    "root_run_id": root_run_id,
                    "old_baseline_version": active_version,
                    "old_baseline_hash": active_hash,
                    "reason": "baseline_reverted",
                },
                data_root=root,
            )
            return ident
    except Exception:
        return None


def find_current(root_run_id: str, *, data_root: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """`root_run_id` 의 현재 승인 기록 보기(없으면 None)."""
    try:
        if not (isinstance(root_run_id, str) and _SAFE_IDENT.fullmatch(root_run_id)):
            return None
        target = {"kind": APPROVAL_KIND, "root_run_id": root_run_id}
        current_path, lock_path = _target_paths(target, data_root=data_root)
        if not current_path.exists():
            return None
        with filelock.exclusive(lock_path):
            ident = _read_current_meta(current_path)["id"]
            if not isinstance(ident, str) or not _ID.fullmatch(ident):
                return None
            _, doc = _record(ident, data_root=data_root)
            if doc["subject"]["root_run_id"] != root_run_id:
                return None
            return _view(doc, data_root=data_root)
    except Exception:
        return None


# ── 실행 단위 기준선 추적기 (`BaselineTracker`) ──────────────────────────────────────────

def _history_mac(
    root_run_id: str, previous: Optional[str], entry: Mapping[str, Any], *, data_root: Optional[Path],
    create: bool = False,
) -> str:
    # 첫 항목은 최초 고정, 이후 항목은 직전 서명과 승인 id 를 잇는다. 승인 결정과 서명 용도를 나눈다.
    payload = _dump({
        "purpose": "verification-history-v1",
        "root_run_id": root_run_id,
        "previous": previous,
        "entry": {k: v for k, v in entry.items() if k != "mac"},
    })
    try:
        return signing.mac(data_root or storage.root(), payload.encode("utf-8"), create=create)
    except signing.KeyUnavailable as exc:
        raise BaselineIntegrityError("signing_key_unavailable", str(exc)) from None


def _authenticate_history(doc: Mapping[str, Any], *, data_root: Optional[Path]) -> None:
    history = doc.get("history")
    if not isinstance(history, list) or not history or not all(isinstance(h, dict) for h in history):
        raise BaselineIntegrityError("sidecar_corrupt", "Verification baseline history is missing")
    first = history[0]
    if not first.get("mac"):
        raise BaselineIntegrityError(
            "unsigned_baseline", "Unsigned verification baseline. Start a new run to pin a trusted baseline.",
        )
    previous = None
    for version, entry in enumerate(history, 1):
        mac = entry.get("mac")
        if (type(entry.get("version")) is not int or entry["version"] != version
                or not isinstance(mac, str) or not _HEX.fullmatch(mac)
                or not hmac.compare_digest(mac, _history_mac(doc["root_run_id"], previous, entry, data_root=data_root))):
            raise BaselineIntegrityError("sidecar_corrupt", "Baseline history authentication failed. Start a new run.")
        previous = mac
    if (doc.get("pinned_version") != 1 or doc.get("pinned_hash") != first["baseline_hash"]
            or doc.get("pinned_at") != first["adopted_at"] or first.get("approval_id") is not None
            or doc.get("has_evaluator") is not first["has_evaluator"]
            or doc.get("active_version") != len(history) or doc.get("active_hash") != history[-1]["baseline_hash"]
            or _digest(doc["active_items"]) != history[-1]["snapshot_hash"]):
        raise BaselineIntegrityError("sidecar_corrupt", "Baseline snapshot does not match its signed history")


def _validate_sidecar_doc(doc: Any) -> dict[str, Any]:
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise BaselineIntegrityError("sidecar_corrupt", "Verification baseline sidecar has invalid schema")
    root_run_id = doc.get("root_run_id")
    pinned_hash = doc.get("pinned_hash")
    active_hash = doc.get("active_hash")
    pinned_version = doc.get("pinned_version")
    active_version = doc.get("active_version")
    active_items = doc.get("active_items")
    history = doc.get("history")
    if (not isinstance(root_run_id, str) or not _SAFE_IDENT.fullmatch(root_run_id)
            or not isinstance(pinned_hash, str) or not _HEX.fullmatch(pinned_hash)
            or not isinstance(active_hash, str) or not _HEX.fullmatch(active_hash)
            or type(pinned_version) is not int or pinned_version != 1
            or type(active_version) is not int or active_version < 1
            or not isinstance(active_items, list)
            or not all(isinstance(it, dict) for it in active_items)):
        raise BaselineIntegrityError("sidecar_corrupt", "Verification baseline sidecar is missing required fields")
    if baseline_hash_of(active_items) != active_hash:
        raise BaselineIntegrityError("sidecar_corrupt", "Verification baseline sidecar hash does not match active_items")
    if doc.get("initially_ignored", {}) != _initially_ignored(active_items):
        raise BaselineIntegrityError("sidecar_corrupt", "Ignored files do not match the active baseline")
    if (not isinstance(history, list) or not history
            or not all(isinstance(h, dict) for h in history)
            or history[0].get("version") != 1
            or history[0].get("baseline_hash") != pinned_hash
            or history[-1].get("version") != active_version
            or history[-1].get("baseline_hash") != active_hash):
        raise BaselineIntegrityError("sidecar_corrupt", "Verification baseline sidecar history is inconsistent")
    for h in history[1:]:
        aid = h.get("approval_id")
        if not isinstance(aid, str) or not _ID.fullmatch(aid):
            raise BaselineIntegrityError("sidecar_corrupt", "Verification baseline adoption history lacks valid approval_id")
    return doc


def _read_sidecar(run_dir: Path) -> Optional[dict[str, Any]]:
    path = Path(run_dir) / SIDECAR_FILE
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise BaselineIntegrityError("sidecar_corrupt", "Verification baseline sidecar must not be a symlink")
    if not path.exists():
        return None
    if not path.is_file():
        raise BaselineIntegrityError("sidecar_corrupt", "Verification baseline sidecar is not a regular file")
    try:
        return _validate_sidecar_doc(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError, RecursionError, OverflowError):
        raise BaselineIntegrityError("sidecar_corrupt", "Verification baseline sidecar could not be read") from None


def load_sidecar_strict(run_dir: Path, *, data_root: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """복구·재개·게시용. 파일이 없으면 None, 서명 또는 내용이 맞지 않으면 오류다."""
    doc = _read_sidecar(run_dir)
    if doc is not None:
        try:
            _authenticate_history(doc, data_root=data_root)
        except (TypeError, ValueError, RecursionError, OverflowError):
            raise BaselineIntegrityError("sidecar_corrupt", "Invalid verification baseline history") from None
    return doc


def load_sidecar(run_dir: Path, *, data_root: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """조회 전용. 서명 이전의 기록은 검증되지 않은 것으로 표시하며 원본은 수정하지 않는다."""
    try:
        doc = _read_sidecar(run_dir)
        if doc is None:
            return None
        if not doc["history"][0].get("mac"):
            return {**doc, "status": "unsigned_baseline", "baseline_intact": False, "verified_baseline_hash": None}
        _authenticate_history(doc, data_root=data_root)
        return doc
    except (BaselineIntegrityError, TypeError, ValueError, RecursionError, OverflowError):
        return None


class BaselineTracker:
    """실행(과 재개 · 되감기 계보) 동안 검증 기준선 상태를 유지한다.

    불변 원칙:
    - `pinned_hash` 는 작업 최초 시작 시점의 해시로 영구 고정된다(재시도 · 재개 · 되감기에서도 재고정 금지).
    - `active_hash` 는 `try_adopt_approved` 로 정확한 사람 승인이 원자적으로 검증·소비된 경우에만 바뀐다.
    - `baseline_intact` (기준선 무결성) 와 `verified_baseline_hash` (해당 기준선에서의 실제 검증 통과) 는 별도 상태다.
    """

    def __init__(
        self,
        *,
        root_run_id: str,
        pinned_at: str,
        pinned_version: int,
        pinned_hash: str,
        active_version: int,
        active_hash: str,
        active_items: list[dict[str, Any]],
        history: list[dict[str, Any]],
        verified_baseline_hash: Optional[str] = None,
        baseline_intact: bool = True,
        has_evaluator: bool = True,
        evaluators_active: Optional[bool] = None,
        status: str = "intact",
        pending_approval_id: Optional[str] = None,
        drifts: Optional[list[dict[str, Any]]] = None,
        data_root: Optional[Path] = None,
    ) -> None:
        self.root_run_id = root_run_id
        self.pinned_at = pinned_at
        self.pinned_version = pinned_version
        self.pinned_hash = pinned_hash
        self.active_version = active_version
        self.active_hash = active_hash
        self.active_items = copy.deepcopy(active_items)
        self.history = copy.deepcopy(history)
        self.verified_baseline_hash = verified_baseline_hash
        self.baseline_intact = bool(baseline_intact)
        self.has_evaluator = bool(has_evaluator)
        self.evaluators_active: Optional[bool] = (
            bool(evaluators_active) if isinstance(evaluators_active, bool) else None
        )
        self.status = status
        self.pending_approval_id = pending_approval_id
        self.drifts: list[dict[str, Any]] = copy.deepcopy(drifts or [])
        self._data_root = Path(data_root) if data_root is not None else None
        self._lock = threading.RLock()

    @classmethod
    def pin_new(
        cls,
        structure: dict[str, Any],
        *,
        run_id: str,
        workspace: Optional[Path] = None,
        registry_dir: Optional[Path] = None,
        data_root: Optional[Path] = None,
    ) -> "BaselineTracker":
        snap = capture_snapshot(structure, workspace=workspace, registry_dir=registry_dir, data_root=data_root)
        now = _now_iso()
        present = [
            it["path"] for it in snap["items"]
            if it["kind"] == "workspace_file" and it["sha256"] != "absent"
        ]
        ignored = ignored_workspace_files(Path(workspace), present) if workspace is not None else set()
        for it in snap["items"]:
            if it["kind"] == "workspace_file" and it["path"] in ignored:
                it["initially_ignored"] = True
        bhash = baseline_hash_of(snap["items"]) if ignored else snap["baseline_hash"]
        initial = {
            "version": 1, "baseline_hash": bhash, "adopted_at": now, "approval_id": None,
            "snapshot_hash": _digest(snap["items"]), "has_evaluator": bool(evaluator_node_ids(structure)),
        }
        initial["mac"] = _history_mac(run_id, None, initial, data_root=data_root, create=True)
        return cls(
            root_run_id=run_id,
            pinned_at=now,
            pinned_version=1,
            pinned_hash=bhash,
            active_version=1,
            active_hash=bhash,
            active_items=snap["items"],
            history=[initial],
            verified_baseline_hash=None,
            baseline_intact=True,
            has_evaluator=initial["has_evaluator"],
            status="intact",
            pending_approval_id=None,
            drifts=[],
            data_root=data_root,
        )

    @classmethod
    def restore_from_lineage(
        cls,
        prev_run: dict[str, Any],
        *,
        ancestor_loader: Optional[Callable[[Any], Optional[dict[str, Any]]]] = None,
        data_root: Optional[Path] = None,
    ) -> Optional["BaselineTracker"]:
        """재개 · 되감기 시 이전 run(또는 조상)의 최신 확정 기준선을 복원한다. 디스크에서 재고정하지 않는다.

        가장 최신의 보호 run(첫 보호 홉)의 sidecar 가 유실 · 손상 · 버전/해시 불일치이면
        옛 조상의 구버전 sidecar 로 되돌리지 않고 즉시 `BaselineIntegrityError` 를 올려 fail-closed 처리한다.
        보호 기능 도입 이전의 legacy run(계보 어디에도 기준선 표지가 없음)만 None 을 돌려준다.
        """
        seen: set[str] = set()
        cur: Optional[dict[str, Any]] = prev_run
        for _ in range(32):
            if not isinstance(cur, dict):
                break
            rid = str(cur.get("run_id") or "")
            if rid:
                seen.add(rid)
            raw_dir = cur.get("run_dir")
            run_dir = Path(raw_dir) if isinstance(raw_dir, str) and raw_dir else None
            summary = cur.get("verification_baseline") if isinstance(cur.get("verification_baseline"), dict) else None
            launch_vb: Optional[dict[str, Any]] = None
            if run_dir is not None:
                launch_path = run_dir / "launch.json"
                if launch_path.is_file() and not launch_path.is_symlink():
                    try:
                        launch_doc = json.loads(launch_path.read_text(encoding="utf-8"))
                        if isinstance(launch_doc, dict) and isinstance(launch_doc.get("verification_baseline"), dict):
                            launch_vb = launch_doc["verification_baseline"]
                    except (OSError, ValueError):
                        pass
            sidecar_exists = run_dir is not None and (
                (run_dir / SIDECAR_FILE).exists() or (run_dir / SIDECAR_FILE).is_symlink()
            )
            hop_protected = summary is not None or launch_vb is not None or sidecar_exists
            if hop_protected:
                if run_dir is None:
                    raise BaselineIntegrityError(
                        "sidecar_missing",
                        "Protected run record is missing run_dir and cannot restore verification baseline sidecar",
                    )
                sidecar = load_sidecar_strict(run_dir, data_root=data_root)
                if sidecar is None:
                    raise BaselineIntegrityError(
                        "sidecar_missing",
                        f"Protected run '{rid or 'unknown'}' is missing its verification baseline sidecar",
                    )
                # 최신 보호 홉의 run.json 요약 및 launch.json 과 root_run_id · pinned_hash · active_version · active_hash 를 대조한다
                if isinstance(summary, dict):
                    if (isinstance(summary.get("root_run_id"), str)
                            and summary["root_run_id"]
                            and summary["root_run_id"] != sidecar["root_run_id"]):
                        raise BaselineIntegrityError(
                            "sidecar_mismatch",
                            "Verification baseline sidecar root_run_id does not match run record",
                        )
                    if (isinstance(summary.get("pinned_hash"), str)
                            and _HEX.fullmatch(summary["pinned_hash"])
                            and summary["pinned_hash"] != sidecar["pinned_hash"]):
                        raise BaselineIntegrityError(
                            "sidecar_mismatch",
                            "Verification baseline sidecar pinned_hash does not match run record",
                        )
                    if (type(summary.get("active_version")) is int
                            and summary["active_version"] != sidecar["active_version"]):
                        raise BaselineIntegrityError(
                            "sidecar_mismatch",
                            "Verification baseline sidecar active_version does not match run record",
                        )
                    if (isinstance(summary.get("active_hash"), str)
                            and _HEX.fullmatch(summary["active_hash"])
                            and summary["active_hash"] != sidecar["active_hash"]):
                        raise BaselineIntegrityError(
                            "sidecar_mismatch",
                            "Verification baseline sidecar active_hash does not match run record",
                        )
                if isinstance(launch_vb, dict):
                    if (isinstance(launch_vb.get("root_run_id"), str)
                            and launch_vb["root_run_id"]
                            and launch_vb["root_run_id"] != sidecar["root_run_id"]):
                        raise BaselineIntegrityError(
                            "sidecar_mismatch",
                            "Verification baseline sidecar root_run_id does not match launch.json",
                        )
                    if (isinstance(launch_vb.get("pinned_hash"), str)
                            and _HEX.fullmatch(launch_vb["pinned_hash"])
                            and launch_vb["pinned_hash"] != sidecar["pinned_hash"]):
                        raise BaselineIntegrityError(
                            "sidecar_mismatch",
                            "Verification baseline sidecar pinned_hash does not match launch.json",
                        )
                    if (type(launch_vb.get("active_version")) is int
                            and sidecar["active_version"] < launch_vb["active_version"]):
                        raise BaselineIntegrityError(
                            "sidecar_mismatch",
                            "Verification baseline sidecar active_version is older than launch.json",
                        )
                root_id = str(sidecar["root_run_id"])
                # 실행 계보(`resumed_from` 체인)를 대조해 다른 실행의 sidecar 를 옮겨 심는 위조를 차단한다
                cur_parent = cur.get("resumed_from")
                if not (isinstance(cur_parent, str) and cur_parent):
                    if rid and root_id != rid:
                        raise BaselineIntegrityError(
                            "sidecar_mismatch",
                            "Verification baseline sidecar root_run_id does not match root run",
                        )
                elif ancestor_loader is not None:
                    lineage_ids: set[str] = set(seen)
                    walk_cur: Optional[dict[str, Any]] = cur
                    reached_root = False
                    for _ in range(32):
                        p_id = walk_cur.get("resumed_from") if isinstance(walk_cur, dict) else None
                        if not (isinstance(p_id, str) and p_id):
                            reached_root = True
                            break
                        if p_id in lineage_ids:
                            break
                        lineage_ids.add(p_id)
                        walk_cur = ancestor_loader(p_id)
                        if not isinstance(walk_cur, dict):
                            break
                        w_rid = str(walk_cur.get("run_id") or "")
                        if w_rid:
                            lineage_ids.add(w_rid)
                    if reached_root and lineage_ids and root_id not in lineage_ids:
                        raise BaselineIntegrityError(
                            "sidecar_mismatch",
                            "Verification baseline sidecar root_run_id does not belong to this run lineage",
                        )
                # 채택 이력(v2+)은 반드시 서버 HMAC 서명이 검증된 브라우저 세션 승인 기록에 근거해야 한다
                for previous, h_entry in zip(sidecar["history"], sidecar["history"][1:]):
                    aid = h_entry.get("approval_id")
                    h_ver = h_entry.get("version")
                    h_hash = h_entry.get("baseline_hash")
                    try:
                        _, app_doc = _record(str(aid), data_root=data_root)
                        if app_doc["state"] == "approved" and app_doc["subject"]["root_run_id"] == root_id:
                            # 채택 직후 중단된 경우 같은 계보의 커밋 의도와 서명된 sidecar 를 대조한다.
                            app_doc = get_approval(str(aid), data_root=data_root)
                    except OSError:
                        raise BaselineIntegrityError("sidecar_corrupt", "Could not recover baseline approval") from None
                    except ApprovalError as exc:
                        if exc.reason in {"unsigned_approval", "signing_key_unavailable"}:
                            raise BaselineIntegrityError(exc.reason, str(exc)) from None
                        raise BaselineIntegrityError(
                            "sidecar_corrupt",
                            "Adopted verification baseline history is not backed by a valid browser-session approval",
                        ) from None
                    if (app_doc["state"] != "consumed"
                            or app_doc["subject"]["root_run_id"] != root_id
                            or app_doc["consumed_by_run_id"] != h_entry["consumed_by_run_id"]
                            or app_doc["old_baseline_hash"] != previous["baseline_hash"]
                            or app_doc["old_baseline_version"] + 1 != h_ver
                            or app_doc["new_baseline_hash"] != h_hash):
                        raise BaselineIntegrityError(
                            "sidecar_corrupt",
                            "Adopted verification baseline history does not match its approval record",
                        )
                return cls(
                    root_run_id=root_id,
                    pinned_at=sidecar["pinned_at"],
                    pinned_version=int(sidecar["pinned_version"]),
                    pinned_hash=sidecar["pinned_hash"],
                    active_version=int(sidecar["active_version"]),
                    active_hash=sidecar["active_hash"],
                    active_items=sidecar["active_items"],
                    history=sidecar["history"],
                    verified_baseline_hash=(
                        sidecar.get("verified_baseline_hash")
                        if isinstance(sidecar.get("verified_baseline_hash"), str)
                        and _HEX.fullmatch(sidecar["verified_baseline_hash"]) else None
                    ),
                    baseline_intact=bool(sidecar.get("baseline_intact", True)),
                    has_evaluator=bool(sidecar.get("has_evaluator", True)),
                    evaluators_active=(
                        sidecar.get("evaluators_active")
                        if isinstance(sidecar.get("evaluators_active"), bool) else None
                    ),
                    status=str(sidecar.get("status") or "intact"),
                    pending_approval_id=(
                        sidecar.get("pending_approval_id")
                        if isinstance(sidecar.get("pending_approval_id"), str) else None
                    ),
                    drifts=sidecar.get("drifts") if isinstance(sidecar.get("drifts"), list) else [],
                    data_root=data_root,
                )
            parent = cur.get("resumed_from")
            if not isinstance(parent, str) or not parent or parent in seen or ancestor_loader is None:
                break
            cur = ancestor_loader(parent)
        return None

    def _evaluator_path_prefix(self) -> str:
        """구버전(`squad:node/`) sidecar 계보를 복원한 경우 같은 접두로 비교해 기존 승인과 호환한다."""
        with self._lock:
            for item in self.active_items:
                if item.get("kind") == "evaluator_node":
                    p = str(item.get("path") or "")
                    if p.startswith("squad:node/"):
                        return "squad:node/"
        return "team:node/"

    def check_current(
        self,
        structure: dict[str, Any],
        *,
        workspace: Optional[Path] = None,
        worktrees: Optional[Mapping[str, str]] = None,
        registry_dir: Optional[Path] = None,
    ) -> CheckResult:
        """현재 워크스페이스 · 노드 worktree · 외부 평가/스킬/평가자/가드레일을 활성 기준선과 비교한다."""
        snap = capture_snapshot(
            structure,
            workspace=workspace,
            registry_dir=registry_dir,
            data_root=self._data_root,
            evaluator_prefix=self._evaluator_path_prefix(),
        )
        current_items = list(snap["items"])
        # 활성 기준선은 잠금 안에서 한 번만 떠서 표식 복원과 비교에 같이 쓴다. 동시 채택이 끼어도 두 판이 섞이지 않는다.
        with self._lock:
            active_hash = self.active_hash
            active_items = copy.deepcopy(self.active_items)
            _authenticate_history({**self.to_run_summary(), "active_items": active_items}, data_root=self._data_root)
        # 승인이 새 예외를 만들지 않도록 고정 시의 경로와 내용이 모두 일치할 때만 표식을 잇는다.
        ignored = _initially_ignored(active_items)
        for it in current_items:
            if it["kind"] == "workspace_file" and ignored.get(it["path"]) == it["sha256"]:
                it["initially_ignored"] = True
        wt_drifts: list[dict[str, Any]] = []

        # 노드별 worktree 가 있는 경우 각 worktree 의 기준선 파일 차이를 정규 worktree_file 항목으로 포함시킨다.
        # 이로써 worktree 변경도 동일한 `baseline_hash_of(items)` 불변식 아래 감지·승인·채택된다.
        if worktrees:
            decl = declared_spec(structure)
            base_ws_map = {
                it["path"]: it for it in current_items
                if it.get("kind") == "workspace_file" and isinstance(it.get("path"), str)
            }
            for nid, wt_str in sorted(worktrees.items()):
                wt_path = Path(wt_str)
                try:
                    wt_st = wt_path.lstat()
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    raise BaselineCollectionError(
                        "workspace_unreadable",
                        f"Could not access node worktree '{nid}': {exc}",
                    ) from None
                if stat.S_ISLNK(wt_st.st_mode) or (hasattr(wt_path, "is_junction") and wt_path.is_junction()):
                    raise BaselineCollectionError(
                        "symlink_rejected",
                        f"Node worktree '{nid}' must not be a symlink",
                    )
                if not stat.S_ISDIR(wt_st.st_mode):
                    raise BaselineCollectionError(
                        "workspace_unreadable",
                        f"Node worktree '{nid}' is not a directory",
                    )
                if workspace is not None:
                    try:
                        if wt_path.resolve() == Path(workspace).resolve():
                            continue
                    except OSError as exc:
                        raise BaselineCollectionError(
                            "workspace_unreadable",
                            f"Could not resolve node worktree '{nid}': {exc}",
                        ) from None
                wt_items = capture_workspace_items(wt_path, decl)
                wt_map = {it["path"]: it for it in wt_items if isinstance(it.get("path"), str)}
                checkout_only = _crlf_checkout_paths(wt_path, base_ws_map, wt_map)
                for rel in sorted(set(base_ws_map) | set(wt_map)):
                    if rel in checkout_only:
                        continue
                    base_it = base_ws_map.get(rel)
                    wt_it = wt_map.get(rel)
                    if wt_it is not None and base_it is not None and wt_it.get("sha256") == base_it.get("sha256"):
                        continue
                    if wt_it is not None:
                        entry = {
                            "kind": "worktree_file",
                            "worktree_node": nid,
                            "category": wt_it.get("category", "verification_file"),
                            "path": rel,
                            "sha256": wt_it["sha256"],
                            "size": wt_it.get("size", 0),
                        }
                        if wt_it.get("line_count") is not None:
                            entry["line_count"] = wt_it["line_count"]
                        current_items.append(entry)
                    elif base_it is not None and base_it.get("sha256") != "absent":
                        current_items.append({
                            "kind": "worktree_file",
                            "worktree_node": nid,
                            "category": base_it.get("category", "verification_file"),
                            "path": rel,
                            "sha256": "absent",
                            "size": 0,
                        })

        current_items = sorted(current_items, key=_item_key)
        current_hash = baseline_hash_of(current_items)
        changes = diff_items(active_items, current_items) if current_hash != active_hash else []
        wt_drifts = [c for c in changes if c.get("worktree_node")]
        intact = current_hash == active_hash and not changes
        return CheckResult(
            intact=intact,
            active_hash=active_hash,
            current_hash=current_hash,
            changes=changes,
            current_items=current_items,
            worktree_drifts=wt_drifts,
        )

    def invalidate_stale_on_revert(self, *, run_dir: Optional[Path] = None) -> Optional[str]:
        """기준선이 원복되어 무결해졌을 때 남아 있는 미소비 대기/승인 요청을 무효화한다."""
        with self._lock:
            inv_id = invalidate_on_revert(
                self.root_run_id,
                active_version=self.active_version,
                active_hash=self.active_hash,
                data_root=self._data_root,
            )
            if inv_id is not None:
                if self.pending_approval_id == inv_id:
                    self.pending_approval_id = None
                self.baseline_intact = True
                if self.status in ("awaiting_approval", "rejected"):
                    self.status = "intact"
                if run_dir is not None:
                    self.save_sidecar(run_dir)
            return inv_id

    def try_adopt_approved(
        self,
        check: CheckResult,
        *,
        consumed_by_run_id: Optional[str] = None,
        run_dir: Optional[Path] = None,
    ) -> Optional[dict[str, Any]]:
        """정확한 승인(`active_version, active_hash -> check.current_hash, changes_hash`)을 원자적으로 채택·소비한다.

        인스턴스 락(`self._lock`)과 대상 파일 락 안에서 실행해 동시 채택 경합에서 실패한 호출이
        먼저 성공한 채택의 메모리 상태를 옛 버전으로 되돌리지 못하게 막는다.
        새 기준선 sidecar 를 먼저 디스크에 영속화한 뒤에만 승인 레코드를 `consumed` 로 전환하고,
        채택 직후 `verified_baseline_hash` 를 비워 옛 기준선의 검증 통과를 재사용하지 못하게 한다.
        """
        if check.intact or not check.changes:
            return None
        try:
            _, changes_hash = _validate_changes(check.changes)
        except ApprovalError:
            return None

        with self._lock:
            # 다른 동시 호출이 이미 이 기준선을 채택했다면 상태를 건드리지 않고 종료한다
            if check.current_hash == self.active_hash or check.active_hash != self.active_hash:
                return None

            prev_state = (
                self.active_version,
                self.active_hash,
                copy.deepcopy(self.active_items),
                self.verified_baseline_hash,
                self.baseline_intact,
                self.evaluators_active,
                self.status,
                self.pending_approval_id,
                copy.deepcopy(self.history),
            )
            mutated = False

            def _restore_prev() -> None:
                (
                    self.active_version,
                    self.active_hash,
                    self.active_items,
                    self.verified_baseline_hash,
                    self.baseline_intact,
                    self.evaluators_active,
                    self.status,
                    self.pending_approval_id,
                    self.history,
                ) = prev_state

            def _persist_before_consume(approved_doc: dict[str, Any]) -> None:
                nonlocal mutated
                _authenticate_history({**self.to_run_summary(), "active_items": self.active_items}, data_root=self._data_root)
                if (approved_doc["subject"]["root_run_id"] != self.root_run_id
                        or baseline_hash_of(check.current_items) != check.current_hash):
                    raise ApprovalError("stale", "Approval does not match this run and snapshot")
                entry = {
                    "version": prev_state[0] + 1,
                    "baseline_hash": check.current_hash,
                    "snapshot_hash": _digest(check.current_items),
                    "adopted_at": _now_iso(),
                    "approval_id": approved_doc["id"],
                    "consumed_by_run_id": consumed_by_run_id or self.root_run_id,
                }
                entry["mac"] = _history_mac(
                    self.root_run_id, self.history[-1]["mac"], entry, data_root=self._data_root,
                )
                mutated = True
                self.active_version = prev_state[0] + 1
                self.active_hash = check.current_hash
                self.active_items = copy.deepcopy(check.current_items)
                self.verified_baseline_hash = None
                self.baseline_intact = True
                self.evaluators_active = None
                self.status = "approved_adopted"
                self.pending_approval_id = None
                self.history = [*prev_state[8], entry]
                if run_dir is not None:
                    try:
                        self.save_sidecar(run_dir)
                    except OSError:
                        _restore_prev()
                        mutated = False
                        raise

            doc = consume_approved(
                self.root_run_id,
                old_baseline_version=prev_state[0],
                old_baseline_hash=prev_state[1],
                new_baseline_hash=check.current_hash,
                changes_hash=changes_hash,
                consumed_by_run_id=consumed_by_run_id or self.root_run_id,
                data_root=self._data_root,
                run_dir=run_dir,
                before_consume=_persist_before_consume,
            )
            if doc is None:
                if mutated:
                    _restore_prev()
                return None
            return doc

    def raise_drift_approval(
        self,
        check: CheckResult,
        *,
        run_id: str,
        team_id: str,
        run_dir: Optional[Path] = None,
    ) -> dict[str, Any]:
        """미승인 기준선 변경에 대해 독립 `verification_baseline` 승인 요청을 기록한다."""
        with self._lock:
            doc = request_approval(
                {
                    "kind": APPROVAL_KIND,
                    "root_run_id": self.root_run_id,
                    "run_id": run_id,
                    "team_id": team_id or "team",
                },
                old_baseline_hash=self.active_hash,
                old_baseline_version=self.active_version,
                new_baseline_hash=check.current_hash,
                changes=check.changes,
                data_root=self._data_root,
            )
            self.pending_approval_id = doc["id"]
            self.status = "rejected" if doc["state"] == "rejected" else "awaiting_approval"
            self.baseline_intact = False
            self.verified_baseline_hash = None
            self.evaluators_active = None
            drift_entry = {
                "detected_at": _now_iso(),
                "old_baseline_version": self.active_version,
                "old_baseline_hash": self.active_hash,
                "new_baseline_hash": check.current_hash,
                "approval_id": doc["id"],
                "approval_state": doc["state"],
                "changed_count": len(check.changes),
                "paths": [str(c.get("path") or "") for c in check.changes[:20]],
            }
            if not self.drifts or self.drifts[-1].get("approval_id") != doc["id"]:
                self.drifts.append(drift_entry)
            else:
                self.drifts[-1] = drift_entry
            if run_dir is not None:
                self.save_sidecar(run_dir)
            return doc

    def mark_intact(
        self,
        *,
        evaluators_active: Optional[bool] = None,
        run_dir: Optional[Path] = None,
    ) -> None:
        """기준선 무결성만 확인됐을 때(검증자 실행 없음) 기록한다. `verified_baseline_hash` 를 채우지 않는다."""
        with self._lock:
            self.baseline_intact = True
            if isinstance(evaluators_active, bool):
                self.evaluators_active = evaluators_active
            if self.status not in ("approved_adopted", "approved_unverified"):
                self.status = "intact"
            if run_dir is not None:
                self.save_sidecar(run_dir)

    def mark_unverified(self, *, status: Optional[str] = None, run_dir: Optional[Path] = None) -> None:
        """기준선은 무결하거나 채택됐으나 검증자 통과가 확인되지 않았을 때 기록한다."""
        with self._lock:
            self.verified_baseline_hash = None
            if status is not None:
                self.status = status
            if run_dir is not None:
                self.save_sidecar(run_dir)

    def mark_verified(self, *, run_dir: Optional[Path] = None) -> None:
        """활성 기준선 위에서 실제 검증자가 통과했음이 확인된 경우에만 호출한다."""
        with self._lock:
            self.baseline_intact = True
            self.verified_baseline_hash = self.active_hash
            self.evaluators_active = True
            if self.status not in ("approved_adopted",):
                self.status = "intact"
            if run_dir is not None:
                self.save_sidecar(run_dir)

    def to_run_summary(self) -> dict[str, Any]:
        """`run.json` · `launch.json` 에 싣는 요약 기록."""
        with self._lock:
            out: dict[str, Any] = {
                "schema": SCHEMA,
                "protected": True,
                "root_run_id": self.root_run_id,
                "pinned_at": self.pinned_at,
                "pinned_version": self.pinned_version,
                "pinned_hash": self.pinned_hash,
                "active_version": self.active_version,
                "active_hash": self.active_hash,
                "verified_baseline_hash": self.verified_baseline_hash,
                "baseline_intact": self.baseline_intact,
                "has_evaluator": self.has_evaluator,
                "status": self.status,
                "pending_approval_id": self.pending_approval_id,
                "item_count": len(self.active_items),
                "history": copy.deepcopy(self.history),
                "drifts": copy.deepcopy(self.drifts),
            }
            if self.evaluators_active is not None:
                out["evaluators_active"] = self.evaluators_active
            return out

    def to_sidecar(self) -> dict[str, Any]:
        """`<run_dir>/verification-baseline.json` 전체 기록(원문·비밀 제외, 메타데이터·해시만)."""
        with self._lock:
            return {
                **self.to_run_summary(),
                "active_items": copy.deepcopy(self.active_items),
                "initially_ignored": _initially_ignored(self.active_items),
            }

    def save_sidecar(self, run_dir: Path) -> None:
        with self._lock:
            run_dir = Path(run_dir)
            run_dir.mkdir(parents=True, exist_ok=True)
            atomic_io.write_json(run_dir / SIDECAR_FILE, self.to_sidecar())


# ── 평가자 실행 중 일시 변경·복구 감시 (`ProtectedMutationMonitor`) ──────────────────────────

def _path_matches_declared_or_auto(rel_posix: str, declared: Mapping[str, list[str]]) -> bool:
    if not rel_posix or _is_secret_path(rel_posix):
        return False
    for key in ("paths", "fixtures", "configs", "checklists"):
        for pat in declared.get(key) or []:
            if _match_pattern_skip_aware(rel_posix, pat):
                return True
    parts = PurePosixPath(rel_posix).parts[:-1]
    if any(seg in _SKIP_DIRS for seg in parts):
        return False
    return classify_workspace_path(rel_posix) is not None


def _stat_tuple(path: Path) -> Optional[tuple[int, int, int, int]]:
    try:
        st = path.lstat()
        return (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    except OSError:
        return None


# 새 폴더 감시가 이보다 늦게 걸리면 그 사이 폴더 안에서 일어난 일을 볼 수 없으므로 실패로 닫는다.
# 평소 등록은 1 ms 안팎이다. 부하가 큰 기계에서 정상 작업이 걸리지 않을 만큼 넉넉히 둔다.
_LATE_WATCH_SECONDS = 0.25
# 새 폴더가 나타난 뒤 이보다 오래 지나 바뀌었고 감시도 그보다 늦게 걸렸으면 그 사이를 볼 수 없었으므로 실패로
# 닫는다(Linux). 파일 시각은 거친 시계로 찍히고, 시간 동기화는 그 시계의 한 칸을 명목 틱보다 10 % 까지 늘린다
# (WSL2 는 4 ms 틱이 4.4 ms 칸으로 찍힌다). 그래서 한 칸 차이는 1 ms 도 안 되는 간격일 수 있어 보지 않고,
# 두 칸 이상(명목 틱의 1.5 배 초과)만 본다. 평가 도구가 폴더를 만들고 곧바로 쓰는 일은 한 칸 안에 들어간다.
_CHANGED_BEFORE_WATCH_SECONDS = 0.006
# 감시를 걸기 전에 사라진 새 폴더는 시각을 읽을 수 없다. 감시 없이 있었던 시간의 상한(생성 알림이 생긴 시각의
# 하한부터, 감시를 걸려 한 때와 삭제 알림이 큐에 있던 때 중 이른 쪽까지)이 이보다 길었으면 실패로 닫는다.
# 곧바로 지우는 임시 폴더는 알림 기록 간격 안쪽이라 걸리지 않는다.
_LATE_VANISHED_WATCH_SECONDS = 0.01
# 쉬는 동안 알림 기록을 남기는 간격(ms). 다음 알림이 생긴 시각의 하한을 이만큼 안으로 좁힌다.
_IDLE_CHECKPOINT_MS = 2
# 홍수 중에도 새 폴더 감시를 먼저 걸도록 밀린 알림을 이만큼 처리할 때마다 커널 큐를 다시 읽는다.
_PRIORITY_CHECK_EVENTS = 64
# 미리 읽어 둔 알림의 상한. 넘으면 커널 큐에 남겨 두고, 큐가 넘치면 감시 실패(IN_Q_OVERFLOW)로 닫는다.
_READ_AHEAD_BYTES = 4 * 1024 * 1024
_coarse_tick_cache: Optional[int] = None


def _coarse_tick_ns() -> int:
    """파일 시각이 쓰는 거친 시계(CLOCK_REALTIME_COARSE)의 한 틱. 모르면 10 ms 로 본다."""
    global _coarse_tick_cache
    if _coarse_tick_cache is None:
        try:
            res = time.clock_getres(5)  # Linux 의 CLOCK_REALTIME_COARSE
        except (AttributeError, OSError, ValueError):
            res = 0.0
        _coarse_tick_cache = int(res * 1_000_000_000) if 0 < res <= 0.1 else 10_000_000
    return _coarse_tick_cache


def _changed_before_watch_ns() -> int:
    return max(_coarse_tick_ns() * 3 // 2, int(_CHANGED_BEFORE_WATCH_SECONDS * 1_000_000_000))
# 분류 일꾼이 밀린 알림을 다 처리할 때까지 기다리는 한도. 넘기면 감시 실패로 닫는다.
_WORKER_DRAIN_SECONDS = 60.0
# Windows 에서 지우는 중(delete pending)인 폴더가 마지막 핸들이 닫혀 사라지기를 기다리는 한도. 그동안은 열면 접근 거부다.
_DELETE_PENDING_SECONDS = 1.0


class _CallbackWorker:
    """감시 스레드는 알림을 읽고 새 폴더에 감시를 거는 일만 하고, 느린 분류는 이 일꾼이 순서대로 처리한다.

    분류가 감시 스레드 안에 있으면 무해한 파일 수천 개만으로 새 폴더 등록을 늦출 수 있다.
    """

    def __init__(self, name: str, on_error: Callable[[], None]) -> None:
        self._queue: queue.SimpleQueue[Optional[tuple[Callable[..., None], tuple[Any, ...]]]] = queue.SimpleQueue()
        self._on_error = on_error
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._started = False

    def start(self) -> None:
        self._thread.start()
        self._started = True

    def put(self, fn: Callable[..., None], *args: Any) -> None:
        self._queue.put((fn, args))

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            fn, args = item
            try:
                fn(*args)
            except Exception:  # noqa: BLE001 — 분류하지 못한 알림이 있으면 그 판정을 믿지 않는다
                try:
                    self._on_error()
                except Exception:  # noqa: BLE001
                    pass
            # 감시 스레드가 인터프리터 잠금을 오래 기다리지 않도록 한 건마다 양보한다.
            time.sleep(0)

    def stop(self, timeout: float) -> bool:
        """밀린 일을 모두 마치면 True. 시작하지 않았으면 할 일이 없다."""
        if not self._started:
            return True
        self._queue.put(None)
        self._thread.join(timeout)
        return not self._thread.is_alive()


_win_api_lock = threading.Lock()
_win_api_cache: Optional[tuple[Any, Any]] = None


def _win_kernel32_api() -> tuple[Any, Any]:
    """Windows `kernel32` 핸들과 `OVERLAPPED` 구조체 프로토타입을 프로세스당 한 번만 초기화한다."""
    global _win_api_cache
    if _win_api_cache is not None:
        return _win_api_cache
    with _win_api_lock:
        if _win_api_cache is not None:
            return _win_api_cache
        import ctypes
        from ctypes import wintypes

        class OVERLAPPED(ctypes.Structure):
            _fields_ = [
                ("Internal", ctypes.c_void_p),
                ("InternalHigh", ctypes.c_void_p),
                ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD),
                ("hEvent", wintypes.HANDLE),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateEventW.restype = wintypes.HANDLE
        kernel32.SetEvent.argtypes = [wintypes.HANDLE]
        kernel32.SetEvent.restype = wintypes.BOOL
        kernel32.ResetEvent.argtypes = [wintypes.HANDLE]
        kernel32.ResetEvent.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.ReadDirectoryChangesW.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL,
            wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(OVERLAPPED), ctypes.c_void_p,
        ]
        kernel32.ReadDirectoryChangesW.restype = wintypes.BOOL
        kernel32.WaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL, wintypes.DWORD]
        kernel32.WaitForMultipleObjects.restype = wintypes.DWORD
        kernel32.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
        kernel32.GetOverlappedResult.restype = wintypes.BOOL
        kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(OVERLAPPED)]
        kernel32.CancelIoEx.restype = wintypes.BOOL
        _win_api_cache = (kernel32, OVERLAPPED)
        return _win_api_cache


class _WinDirWatcher:
    """ReadDirectoryChangesW 는 종류를 반환하지 않으므로 디렉터리 이름은 별도 핸들(`directories=True`)로 받는다."""

    def __init__(
        self, directory: Path, on_rel_path: Callable[[str], None],
        *,
        directories: bool = False,
        dir_filter: Optional[Callable[[str], bool]] = None,
        on_dir_event: Optional[Callable[[str], None]] = None,
        on_link: Optional[Callable[[str, Optional[str]], None]] = None,
    ) -> None:
        self._dir = Path(directory)
        self._on_rel_path = on_rel_path
        self._directories = directories
        self._dir_filter = dir_filter
        self._on_dir_event = on_dir_event
        self._on_link = on_link
        self._worker = _CallbackWorker("vb-win-classify", self._worker_failed)
        self._stop_event: Any = None
        self._armed = False
        self._failed = False
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()

    def _worker_failed(self) -> None:
        self._failed = True

    def start(self) -> bool:
        if os.name != "nt" or not self._dir.is_dir():
            return False
        kernel32, _ = _win_kernel32_api()
        stop_ev = kernel32.CreateEventW(None, True, False, None)
        if not stop_ev:
            return False
        self._stop_event = stop_ev
        self._worker.start()
        self._thread = threading.Thread(target=self._run, name="vb-win-watch", daemon=True)
        self._thread.start()
        return self._ready.wait(timeout=1.0) and self._armed and not self._failed

    def _run(self) -> None:
        import ctypes
        import struct
        from ctypes import wintypes

        kernel32, OVERLAPPED = _win_kernel32_api()
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
        FILE_LIST_DIRECTORY = 0x0001
        FILE_SHARE_ALL = 0x00000001 | 0x00000002 | 0x00000004
        OPEN_EXISTING = 3
        FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
        FILE_FLAG_OVERLAPPED = 0x40000000
        # 폴더 핸들은 이름에 더해 속성 변경도 받는다. 정션은 빈 폴더로 먼저 생긴 뒤 재분석 지점이 붙는다.
        NOTIFY_FILTER = (
            0x00000002 | 0x00000004 if self._directories
            else 0x00000001 | 0x00000008 | 0x00000010 | 0x00000040
        )
        ERROR_IO_PENDING = 997
        WAIT_OBJECT_0 = 0

        CreateFileW = kernel32.CreateFileW
        CreateEventW = kernel32.CreateEventW
        ResetEvent = kernel32.ResetEvent
        ReadDirectoryChangesW = kernel32.ReadDirectoryChangesW
        WaitForMultipleObjects = kernel32.WaitForMultipleObjects
        GetOverlappedResult = kernel32.GetOverlappedResult
        CancelIoEx = kernel32.CancelIoEx
        CloseHandle = kernel32.CloseHandle

        dir_handle = CreateFileW(
            str(self._dir), FILE_LIST_DIRECTORY, FILE_SHARE_ALL, None,
            OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OVERLAPPED, None,
        )
        if not dir_handle or dir_handle == INVALID_HANDLE_VALUE:
            self._ready.set()
            return
        io_ev = CreateEventW(None, True, False, None)
        if not io_ev:
            CloseHandle(dir_handle)
            self._ready.set()
            return
        buf = ctypes.create_string_buffer(65536)
        handles_arr = (wintypes.HANDLE * 2)(io_ev, self._stop_event)
        try:
            while True:
                ResetEvent(io_ev)
                ov = OVERLAPPED()
                ov.hEvent = io_ev
                nbytes = wintypes.DWORD(0)
                ok = ReadDirectoryChangesW(
                    dir_handle, buf, len(buf), True, NOTIFY_FILTER,
                    ctypes.byref(nbytes), ctypes.byref(ov), None,
                )
                err = ctypes.get_last_error()
                if not ok and err != ERROR_IO_PENDING:
                    self._failed = True
                    break
                if not self._armed:
                    self._armed = True
                    self._ready.set()
                wait_res = WaitForMultipleObjects(2, handles_arr, False, 0xFFFFFFFF)
                if wait_res == WAIT_OBJECT_0 + 1:
                    CancelIoEx(dir_handle, ctypes.byref(ov))
                    transferred = wintypes.DWORD(0)
                    completed = GetOverlappedResult(dir_handle, ctypes.byref(ov), ctypes.byref(transferred), True)
                    if not completed and ctypes.get_last_error() != 995:  # ERROR_OPERATION_ABORTED
                        self._failed = True
                    if completed and not transferred.value:
                        self._failed = True
                    if transferred.value > 0:
                        self._parse_notifications(buf.raw[:transferred.value], struct)
                    break
                if wait_res != WAIT_OBJECT_0:
                    CancelIoEx(dir_handle, ctypes.byref(ov))
                    self._failed = True
                    break
                transferred = wintypes.DWORD(0)
                if (not GetOverlappedResult(dir_handle, ctypes.byref(ov), ctypes.byref(transferred), False)
                        or not transferred.value):
                    self._failed = True
                    break
                self._parse_notifications(buf.raw[:transferred.value], struct)
        except Exception:  # noqa: BLE001
            self._failed = True
        finally:
            self._ready.set()
            CloseHandle(io_ev)
            CloseHandle(dir_handle)

    def _parse_notifications(self, raw: bytes, struct_mod: Any) -> None:
        offset = 0
        limit = len(raw)
        while offset + 12 <= limit:
            next_off, action, name_len = struct_mod.unpack_from("<III", raw, offset)
            name_start = offset + 12
            name_end = name_start + name_len
            if name_end > limit or not name_len or name_len % 2:
                raise OSError("Invalid verification notification")
            rel = raw[name_start:name_end].decode("utf-16-le").replace("\\", "/")
            if self._directories:
                self._directory_changed(rel, action)
            else:
                self._worker.put(self._on_rel_path, rel)
            if next_off == 0:
                break
            offset += next_off

    def _allowed(self, rel: str) -> bool:
        return self._dir_filter is None or self._dir_filter(rel)

    def _report_link(self, rel: str, path: Path) -> None:
        # 대상은 지금 읽어 둔다. 링크가 곧 사라져도 무엇을 가리켰는지는 판정할 수 있다.
        if self._on_link is not None:
            self._worker.put(self._on_link, rel, _link_target(path))

    def _directory_changed(self, rel: str, action: int) -> None:
        if not self._allowed(rel):
            return
        if action in (2, 4):  # REMOVED, RENAMED_OLD_NAME
            if self._on_dir_event is not None:
                self._worker.put(self._on_dir_event, rel)
            return
        if action == 3:  # MODIFIED: 폴더가 나중에 정션 · 링크로 바뀌었는지만 본다
            try:
                st = os.lstat(self._dir / rel)
            except OSError:
                return
            if _is_link_stat(st):
                self._report_link(rel, self._dir / rel)
            return
        if action not in (1, 5):  # ADDED, RENAMED_NEW_NAME
            return
        # 외부에서 옮겨 온 트리에는 자식별 생성 알림이 없으므로 바로 열거한다. 그 안에서 새로 생기는 파일은
        # 하위 트리 감시가 따로 받는다. 열거 전에 사라진 폴더는 임시 폴더와 구별할 수 없어 실패로 보지 않는다
        # (바깥에서 들였다가 곧바로 내보낸 폴더도 같은 모양이다. 쓸 만큼 머문 폴더는 여기서 열거된다).
        pending = [rel]
        while pending:
            folder = pending.pop()
            path = self._dir / folder
            try:
                st: Optional[os.stat_result] = os.lstat(path)
            except FileNotFoundError:
                continue
            except OSError:
                st = None  # 지우는 중일 수 있다 — 아래 열거가 기다려 가린다
            if st is not None and _is_link_stat(st):
                self._report_link(folder, path)
                continue
            if st is not None and not stat.S_ISDIR(st.st_mode):
                continue
            listed = self._list_new_dir(path)
            if listed is None:
                continue
            for entry in listed:
                child = f"{folder}/{entry.name}"
                try:
                    est = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if _is_link_stat(est):
                    if self._allowed(child):
                        self._report_link(child, Path(entry.path))
                    self._worker.put(self._on_rel_path, child)
                elif stat.S_ISDIR(est.st_mode):
                    if self._allowed(child):
                        pending.append(child)
                else:
                    self._worker.put(self._on_rel_path, child)

    @staticmethod
    def _list_new_dir(path: Path) -> Optional[list[os.DirEntry[str]]]:
        """새 폴더의 항목. 이미 사라졌으면 None.

        Windows 는 지우는 중(delete pending)인 폴더를 마지막 핸들이 닫힐 때까지 접근 거부로 돌려준다 — 평가 도구가 만들고
        곧바로 지운 임시 폴더가 부하 속에서 이 모양으로 온다. 그런 폴더는 잠깐 기다려 사라지는지 본다. 비우지 않은 폴더는
        지울 수 없으니 그 안의 파일은 하위 트리 파일 감시가 이미 받았다. 끝내 사라지지 않고 열 수도 없는 폴더는 내용을
        볼 수 없으므로 예외를 그대로 올린다(감시 실패 = 검증 실패).
        """
        deadline = time.monotonic() + _DELETE_PENDING_SECONDS
        while True:
            try:
                with os.scandir(path) as entries:
                    return list(entries)
            except (FileNotFoundError, NotADirectoryError):
                return None
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
            time.sleep(0.005)
            try:
                os.lstat(path)
            except FileNotFoundError:
                return None
            except OSError:
                pass

    def stop(self) -> None:
        if self._stop_event is None:
            return
        try:
            kernel32, _ = _win_kernel32_api()
            kernel32.SetEvent(self._stop_event)
            if self._thread is not None:
                self._thread.join(timeout=2.0)
                if self._thread.is_alive():
                    self._failed = True
            kernel32.CloseHandle(self._stop_event)
            # 감시 스레드가 넘긴 분류를 모두 마친 뒤에야 판정을 낸다.
            if not self._worker.stop(timeout=_WORKER_DRAIN_SECONDS):
                self._failed = True
            if self._failed:
                raise OSError("Verification watcher lost")
        finally:
            self._stop_event = None
            self._thread = None


_linux_audit_lock = threading.Lock()
_linux_audit_installed = False
_linux_active_watches: tuple[_LinuxInotifyWatcher, ...] = ()
_LINUX_NAMESPACE_EVENTS = frozenset({"os.mkdir", "os.remove", "os.rename", "os.rmdir", "os.symlink"})


def _audit_abspath(raw: Any, dir_fd: Any) -> str:
    path = os.fsdecode(raw)
    if not os.path.isabs(path) and isinstance(dir_fd, int) and dir_fd != -1:
        path = os.path.join(os.readlink(f"/proc/self/fd/{dir_fd}"), path)
    return os.path.abspath(path)


def _linux_namespace_event(event: str, args: tuple[Any, ...]) -> None:
    """Nabla 프로세스 안의 생성·삭제·이동·링크로 inotify 등록 전 공백을 보완한다. 조회와 파일 내용은 관찰하지 않는다."""
    watches = _linux_active_watches
    if not watches or event not in _LINUX_NAMESPACE_EVENTS:
        return
    try:
        dst: Optional[str] = None
        if event == "os.rename":  # (src, dst, src_dir_fd, dst_dir_fd)
            src = _audit_abspath(args[0], args[2])
            dst = _audit_abspath(args[1], args[3])
        elif event == "os.symlink":  # (대상, 링크, dir_fd): 대상 글자는 링크가 놓인 폴더 기준이다
            dst = _audit_abspath(args[1], args[2])
            target = os.fsdecode(args[0])
            src = os.path.abspath(target if os.path.isabs(target) else os.path.join(os.path.dirname(dst), target))
        elif event == "os.mkdir":  # (path, mode, dir_fd)
            src = _audit_abspath(args[0], args[2])
        else:  # os.remove · os.rmdir: (path, dir_fd)
            src = _audit_abspath(args[0], args[1])
    except Exception:  # 경로를 못 읽으면 어느 감시의 일인지 모른다. 원래 파일 연산은 방해하지 않는다.
        for watch in watches:
            if watch._on_overflow is not None:
                watch._on_overflow()
        return
    for watch in watches:
        prefix = watch._root_prefix
        if not (src.startswith(prefix) or (dst is not None and dst.startswith(prefix))):
            continue
        try:
            watch._namespace_event(event, src, dst)
        except Exception:  # 관찰 실패는 해당 감시의 판정에만 반영한다(동시에 도는 다른 실행은 건드리지 않는다).
            if watch._on_overflow is not None:
                watch._on_overflow()


class _LinuxInotifyWatcher:
    """Linux `inotify` 기반 비동기 디렉터리 변경 감시자(외부 의존성 없음 · 누수 없는 FD 정리)."""

    _IN_MODIFY = 0x00000002
    _IN_ATTRIB = 0x00000004
    _IN_MOVED_FROM = 0x00000040
    _IN_MOVED_TO = 0x00000080
    _IN_CREATE = 0x00000100
    _IN_DELETE = 0x00000200
    _IN_DELETE_SELF = 0x00000400
    _IN_MOVE_SELF = 0x00000800
    _IN_Q_OVERFLOW = 0x00004000
    _IN_ISDIR = 0x40000000
    _WATCH_MASK = (
        _IN_MODIFY | _IN_ATTRIB  # 쓰기 가능으로 열었다가 그대로 닫는 것은 변경이 아니다
        | _IN_MOVED_FROM | _IN_MOVED_TO | _IN_CREATE | _IN_DELETE
        | _IN_DELETE_SELF | _IN_MOVE_SELF
    )
    _IN_ONLYDIR = 0x01000000
    _IN_DONT_FOLLOW = 0x02000000
    _IN_IGNORED = 0x00008000

    def __init__(
        self,
        directory: Path,
        on_rel_path: Callable[[str], None],
        *,
        recursive: bool = True,
        dir_filter: Optional[Callable[[str], bool]] = None,
        on_dir_event: Optional[Callable[[str], None]] = None,
        on_link: Optional[Callable[[str, Optional[str]], None]] = None,
        on_late: Optional[Callable[[str], None]] = None,
        on_overflow: Optional[Callable[[], None]] = None,
    ) -> None:
        self._dir = Path(directory)
        self._root_prefix = os.path.join(os.path.abspath(directory), "")
        self._pending_dirs: set[str] = set()
        self._pending_lock = threading.Lock()
        self._on_rel_path = on_rel_path
        self._recursive = recursive
        self._dir_filter = dir_filter
        self._on_dir_event = on_dir_event
        self._on_link = on_link
        self._on_late = on_late
        self._on_overflow = on_overflow
        self._worker = _CallbackWorker("vb-linux-classify", self._worker_failed)
        self._libc: Any = None
        self._inotify_fd: Optional[int] = None
        self._wake_r: Optional[int] = None
        self._wake_w: Optional[int] = None
        self._wd_to_rel: dict[int, str] = {}
        self._stop_lock = threading.Lock()
        self._stopped = False
        self._armed = False
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._last_errno = 0
        # 읽은 알림 바이트 누계와 (큐 끝 위치, 큐를 재기 직전 단조 시각, 잰 직후 단조 시각, 잰 직후 벽시계 ns) 기록.
        # 그 위치보다 뒤의 알림은 재기 직전 뒤에 생겼고(하한), 앞의 알림은 잰 직후 전에 생겼다(상한).
        self._consumed = 0
        self._queued_by: deque[tuple[int, float, float, int]] = deque()
        self._queued_before: Optional[tuple[int, float, float, int]] = None
        self._idle_record = False
        # 읽었지만 아직 순서대로 처리하지 않은 알림과, 그 안에서 먼저 감시를 건 새 폴더(알림 위치 → 등록 결과)
        self._backlog: deque[tuple[int, bytes]] = deque()
        self._backlog_bytes = 0
        self._early: dict[int, tuple[str, float, bool, float, bool]] = {}
        # 감사 훅이 보지 못한 새 폴더 → (생성 알림이 생긴 시각의 하한, 감시를 걸려 한 시각, 걸렸는가). 지울 때 짝을 맞춘다.
        self._dir_births: dict[str, tuple[float, float, bool]] = {}
        self._watch_was_new = False
        self._watch_rt = 0
        self._start_rt_ns = 0
        self._start_mono = 0.0
        self._statx: Any = None

    def _worker_failed(self) -> None:
        if self._on_overflow is not None:
            self._on_overflow()

    def _allowed(self, rel: str) -> bool:
        return self._dir_filter is None or self._dir_filter(rel)

    def _add_watch_dir(self, path: Path, rel_posix: str) -> bool:
        if self._inotify_fd is None or self._libc is None:
            return False
        try:
            raw_path = os.fsencode(str(path))
        except OSError:
            return False
        # 감시가 걸리기 직전의 벽시계(감시 전 변경 판정의 기준, `_register_tree`).
        self._watch_rt = time.time_ns()
        wd = int(self._libc.inotify_add_watch(
            self._inotify_fd, raw_path, self._WATCH_MASK | self._IN_ONLYDIR | self._IN_DONT_FOLLOW,
        ))
        if wd < 0:
            import ctypes

            self._last_errno = ctypes.get_errno()
            return False
        # 부모 스캔과 대기 중인 IN_CREATE 가 같은 하위 디렉터리를 연이어 등록할 수 있다.
        if self._armed and self._wd_to_rel.get(wd) != rel_posix:
            self._close_registration_gap(rel_posix)
        # 이미 감시하던 폴더(안에서 옮긴 폴더 · 다시 본 폴더)에는 감시 공백이 없었다.
        self._watch_was_new = wd not in self._wd_to_rel
        self._wd_to_rel[wd] = rel_posix
        return True

    def _in_pending(self, rel: str) -> bool:
        with self._pending_lock:
            return os.path.dirname(rel) in self._pending_dirs

    def _namespace_event(self, event: str, src: str, dst: Optional[str] = None) -> None:
        """감사 훅이 시스템 호출 직전에 부른다. 등록 전 폴더 · 바깥과 오가는 항목을 그 자리에서 보고한다."""
        root = self._root_prefix
        src_rel = src[len(root):] if src.startswith(root) else None
        dst_rel = dst[len(root):] if (dst is not None and dst.startswith(root)) else None
        if event == "os.mkdir":
            # 이미 있던 폴더의 exist_ok 호출은 제외한다.
            if src_rel and self._allowed(src_rel) and not os.path.lexists(src):
                with self._pending_lock:
                    self._pending_dirs.add(src_rel)
            return
        if event == "os.symlink":
            # 링크 하나로 바깥 폴더가 감시 안으로 들어온다. 링크가 곧 사라져도 만들 때 대상을 판정한다.
            if dst_rel and self._on_link is not None and self._allowed(dst_rel):
                parent = os.path.dirname(dst_rel)
                if not parent or self._allowed(parent):
                    self._on_link(dst_rel, src)
            return
        if event == "os.rename" and dst_rel:
            # 바깥에서 들여오거나 등록 전 폴더로 옮기는 트리는 inotify 가 내용을 볼 수 없으니 지금 열거한다.
            if src_rel is None or self._in_pending(dst_rel) or self._in_pending(src_rel):
                self._report_tree(src, dst_rel)
        if src_rel and self._in_pending(src_rel) and event in ("os.remove", "os.rename"):
            # 등록 전 폴더에서 지우거나 내보내는 항목은 지금 보고한다(지운 폴더는 비어 있다).
            self._report_tree(src, src_rel)

    def _report_tree(self, src: str, rel: str) -> None:
        """`src` 를 `rel` 자리의 항목으로 보고 그 아래 파일 · 링크를 모두 보고한다(감사 훅의 같은 스레드에서)."""
        try:
            st = os.lstat(src)
        except OSError:
            return  # 없는 원본: 연산 자체가 실패한다
        if not stat.S_ISDIR(st.st_mode):
            if stat.S_ISLNK(st.st_mode) and self._on_link is not None and self._allowed(rel):
                self._on_link(rel, _link_target(Path(src)))
            self._on_rel_path(rel)
            return
        if not self._allowed(rel):
            return
        inspected = 0
        stack = [(src, rel)]
        while stack:
            cur, cur_rel = stack.pop()
            with os.scandir(cur) as entries:
                listed = list(entries)
            for entry in listed:
                inspected += 1
                if inspected > MAX_FILES:
                    raise OSError("Moved verification directory is too large to inspect")
                child = f"{cur_rel}/{entry.name}"
                if entry.is_symlink():
                    if self._on_link is not None and self._allowed(child):
                        self._on_link(child, _link_target(Path(entry.path)))
                    self._on_rel_path(child)
                elif entry.is_dir(follow_symlinks=False):
                    if entry.name != ".git" and entry.name.lower() not in _SECRET_DIR_NAMES and self._allowed(child):
                        stack.append((entry.path, child))
                else:
                    self._on_rel_path(child)

    def _close_registration_gap(self, rel: str) -> None:
        # 새 디렉터리에는 inotify 가 상속되지 않는다. 이 프로세스에서 만든 폴더는 등록 전의 삭제·이동을
        # 감사 훅이 이미 보고했으므로 여기서 추적을 닫는다. 다른 프로세스가 만든 폴더는 세 겹으로 닫는다.
        # (1) 홍수에 밀리지 않도록 새 폴더 감시를 밀린 알림보다 먼저 건다(`_read_queued`).
        # (2) 등록 직후 열거가 남아 있는 파일을 모두 보고하고, 폴더가 나타난 뒤(생성 시각 또는 들어온 알림 시각)
        #     파일 시각 두 칸 넘게 지나 바뀌었는데 감시도 그만큼 늦었으면 실패로 닫는다(`_register_tree`). 감시 전에
        #     사라진 폴더는 생성 알림 하한부터 감시를 걸려 한 때까지가 길었으면 실패다(`_check_unwatched_removal`).
        # (3) 등록이 `_LATE_WATCH_SECONDS` 보다 늦었으면 시각 판정 없이 실패로 닫는다.
        # ⚠️ 남은 한계: 감시 전의 새 폴더 안에서 파일 시각 두 칸(기본 4 ms 틱이면 9 ms 안쪽) 안에 만들었다가 지운
        # 파일은 등록이 그보다 늦으면 비특권 Linux 에서 되찾을 수 없다(파일시스템 단위 fanotify 는 CAP_SYS_ADMIN,
        # 음성 dentry 는 단순 조회와 삭제를 가르지 못한다). 바깥에서 옮겨 들인 폴더는 생성 시각이 아니라 들어온
        # 알림 시각에서 재므로 우리 스레드가 그 알림을 읽기 전에 멈춰 있던 동안은 가리지 못한다. 외부에서 만든 새
        # 폴더를 전부 실패로 보면 평가 도구가 늘 만드는 test-results · *.egg-info · 보고서 폴더마다 검증이 깨지므로
        # 그렇게 하지 않는다. Windows 는 하위 트리 전체를 한 번에 감시해 파일에는 이 공백이 없다.
        with self._pending_lock:
            self._pending_dirs.discard(rel)

    def _is_audited(self, rel: str) -> bool:
        """감사 훅이 만드는 것을 본 폴더(이 프로세스가 만들었고 아직 감시 전)."""
        with self._pending_lock:
            return rel in self._pending_dirs

    def _dir_times(self, path: Path) -> Optional[tuple[Optional[int], int]]:
        """(생성 시각 ns 또는 None, 변경 시각 ns). 폴더가 이미 사라졌으면 None."""
        try:
            raw_path = os.fsencode(str(path))
        except (OSError, UnicodeError):
            return None
        if self._statx is not None:
            import ctypes

            buf = ctypes.create_string_buffer(256)
            # AT_FDCWD, AT_SYMLINK_NOFOLLOW, STATX_BTIME | STATX_CTIME
            if int(self._statx(-100, raw_path, 0x100, 0x800 | 0x80, buf)) == 0:
                mask = struct.unpack_from("=I", buf, 0)[0]
                if mask & 0x80:
                    c_sec, c_nsec = struct.unpack_from("=qI", buf, 96)
                    birth: Optional[int] = None
                    if mask & 0x800:
                        b_sec, b_nsec = struct.unpack_from("=qI", buf, 80)
                        birth = b_sec * 1_000_000_000 + b_nsec
                    return birth, c_sec * 1_000_000_000 + c_nsec
        try:
            return None, os.lstat(path).st_ctime_ns
        except OSError:
            return None

    def _register_tree(
        self,
        root_path: Path,
        base_rel: str,
        *,
        report_existing: bool = False,
        appeared_rt_ns: Optional[int] = None,
        created: bool = False,
    ) -> tuple[float, bool]:
        """각 디렉터리를 열거하기 전에 감시를 먼저 건다. (맨 위 폴더 감시를 건(또는 사라진 것을 안) 시각, 걸렸는가).

        새로 감시하는 폴더마다 나타난 시각(만든 폴더는 생성 시각, 옮겨 들인 폴더는 들어온 알림이 큐에 있던 시각
        `appeared_rt_ns`)을 감시를 걸기 직전 시각, 변경 시각과 견준다. 감시도 변경도 나타난 뒤 두 칸 넘게 늦었으면
        감시 전의 일을 볼 수 없었으므로 실패다. 감시가 그보다 일렀다면 그 뒤의 변경은 감시가 받았다.
        """
        pending = [(root_path, base_rel)]
        watched_at: Optional[float] = None
        registered = False
        top = True
        threshold = _changed_before_watch_ns()
        reference = appeared_rt_ns
        while pending:
            path, rel = pending.pop()
            if self._stopped and not report_existing:
                raise OSError("Cannot register verification directory watch")
            audited = report_existing and self._is_audited(rel)
            self._last_errno = 0
            ok = self._add_watch_dir(path, rel)
            watch_rt = self._watch_rt
            if watched_at is None:
                watched_at = time.monotonic()
            if not ok:
                # 등록 전에 사라진 하위 폴더에는 감시할 것이 없다(임시 폴더). 뿌리와 그 밖의 실패는 감시 실패다.
                if rel and self._last_errno in (errno.ENOENT, errno.ENOTDIR):
                    top = False
                    continue
                raise OSError("Cannot register verification directory watch")
            if top:
                registered = True
            if (report_existing and not audited and self._watch_was_new
                    and self._on_late is not None and reference is not None):
                times = self._dir_times(path)
                if times is not None:
                    birth, changed = times
                    # 생성 시각은 커널이 남기므로 우리 스레드가 늦게 읽어도 흔들리지 않는다. 감시를 시작하기 전에
                    # 생긴 폴더(바깥에서 만들어 옮겨 온 트리)의 생성 시각은 기준이 되지 못한다.
                    if top and created and birth is not None and birth >= self._start_rt_ns - _coarse_tick_ns():
                        reference = birth
                    appeared = reference if birth is None else max(reference, birth)
                    # 감시를 걸기 직전이 나타난 뒤 두 칸 안이면, 두 칸 넘게 뒤의 변경은 감시를 건 뒤의 일이다.
                    if changed - appeared > threshold and watch_rt - appeared > threshold:
                        self._worker.put(self._on_late, rel)
            top = False
            if not self._recursive:
                continue
            try:
                with os.scandir(path) as entries:
                    listed = list(entries)
            except (FileNotFoundError, NotADirectoryError):
                if not rel:
                    raise
                continue
            for entry in listed:
                child = f"{rel}/{entry.name}" if rel else entry.name
                try:
                    is_link = entry.is_symlink()
                    is_dir = not is_link and entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if is_dir:
                    if entry.name == ".git" or entry.name.lower() in _SECRET_DIR_NAMES:
                        continue
                    if self._allowed(child):
                        pending.append((Path(entry.path), child))
                elif report_existing:
                    if is_link and self._on_link is not None and self._allowed(child):
                        target = _link_target(Path(entry.path))
                        if target is not None:
                            self._worker.put(self._on_link, child, target)
                    self._worker.put(self._on_rel_path, child)
        return (watched_at if watched_at is not None else time.monotonic()), registered

    def start(self) -> bool:
        global _linux_audit_installed, _linux_active_watches
        if not sys.platform.startswith("linux") or not self._dir.is_dir():
            return False
        import ctypes
        import ctypes.util

        libc_name = ctypes.util.find_library("c") or "libc.so.6"
        try:
            # 감시 걸기와 시각 읽기는 인터프리터 잠금을 쥔 채 부른다(PyDLL, 둘 다 짧은 시스템 호출이다). 잠금을 놓았다
            # 다시 받는 사이에 다른 스레드가 바쁘면 수 ms 가 밀리고, 그동안의 변경은 감시 앞뒤를 가를 수 없다.
            libc = ctypes.PyDLL(libc_name, use_errno=True)
            libc.inotify_init1.argtypes = [ctypes.c_int]
            libc.inotify_init1.restype = ctypes.c_int
            libc.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
            libc.inotify_add_watch.restype = ctypes.c_int
        except (OSError, AttributeError):
            return False
        try:
            # glibc 2.28 이상. 없으면 생성 시각 없이 변경 시각(lstat)만으로 잰다.
            statx = libc.statx
            statx.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p]
            statx.restype = ctypes.c_int
            self._statx = statx
        except AttributeError:
            self._statx = None
        flags = getattr(os, "O_NONBLOCK", 0x0800) | getattr(os, "O_CLOEXEC", 0x80000)
        ifd = int(libc.inotify_init1(flags))
        if ifd < 0:
            return False
        try:
            wake_r, wake_w = os.pipe()
            os.set_blocking(wake_r, False)
            os.set_blocking(wake_w, False)
        except OSError:
            try:
                os.close(ifd)
            except OSError:
                pass
            return False
        self._libc = libc
        self._inotify_fd = ifd
        self._wake_r = wake_r
        self._wake_w = wake_w
        self._worker.start()
        if self._on_dir_event is not None:
            # CPython 훅은 제거할 수 없으므로 프로세스에 하나만 설치하고 감시 대상은 실행 중에만 둔다.
            with _linux_audit_lock:
                if not _linux_audit_installed:
                    sys.addaudithook(_linux_namespace_event)
                    _linux_audit_installed = True
                _linux_active_watches += (self,)
        self._thread = threading.Thread(target=self._run, name="vb-linux-watch", daemon=True)
        self._thread.start()
        return self._ready.wait(timeout=2.0) and self._armed

    def _queued_bytes(self) -> int:
        """커널 큐에 쌓인 알림 바이트 수(FIONREAD). 읽지 못하면 -1."""
        try:
            import fcntl
            import termios

            raw = fcntl.ioctl(self._inotify_fd, termios.FIONREAD, b"\0\0\0\0")
            return int(struct.unpack("i", raw)[0])
        except (OSError, ImportError, AttributeError, TypeError, ValueError, struct.error):
            return -1

    def _born_by(self, event_start: int) -> tuple[float, int]:
        """`event_start` 위치의 알림이 큐에 이미 있던 첫 기록(단조 시각, 벽시계 ns). 기록이 없으면 지금."""
        records = self._queued_by
        if records and records[0][0] > event_start:
            return records[0][2], records[0][3]
        # 먼저 거는 등록은 가장 최근에 읽은 알림을 다루므로 뒤에서부터 찾는다(기록은 위치 순서다).
        found: Optional[tuple[int, float, float, int]] = None
        for record in reversed(records):
            if record[0] <= event_start:
                break
            found = record
        if found is None:
            return time.monotonic(), time.time_ns()
        return found[2], found[3]

    def _born_after(self, event_start: int) -> float:
        """`event_start` 위치의 알림이 아직 큐에 없던 마지막 기록의 단조 시각(알림이 생긴 시각의 하한)."""
        for record in reversed(self._queued_by):
            if record[0] <= event_start:
                return record[1]
        if self._queued_before is not None and self._queued_before[0] <= event_start:
            return self._queued_before[1]
        return self._start_mono

    def _checkpoint(self) -> int:
        """큐 끝 위치를 기록하고 큐에 남은 바이트 수를 돌려준다(읽지 못하면 -1).

        지금 큐에 있는 알림은 잰 직후 전에 생겼고, 그 뒤의 알림은 재기 직전 뒤에 생긴다. 재는 호출은 인터프리터
        잠금을 놓으므로 돌아와 잠금을 다시 받기까지 밀릴 수 있다 — 하한과 상한을 따로 적는 까닭이다.
        """
        before = time.monotonic()
        queued = self._queued_bytes()
        if queued >= 0:
            record = (self._consumed + queued, before, time.monotonic(), time.time_ns())
            if queued == 0 and self._idle_record and self._queued_by and self._queued_by[-1][0] == record[0]:
                # 쉬는 동안의 기록은 마지막 하나면 된다. 방금 읽은 알림의 상한 기록은 덮지 않는다.
                self._queued_by[-1] = record
            else:
                self._queued_by.append(record)
            self._idle_record = queued == 0
        return queued

    def _read_queued(self) -> None:
        """커널 큐에 지금 있는 알림을 읽어 밀린 목록 뒤에 붙이고, 그 안의 새 폴더에는 감시를 먼저 건다.

        분류할 알림이 수천 개 밀려 있어도 새 폴더 등록이 그 뒤에 서지 않는다(홍수로 등록을 늦추는 우회).
        """
        while self._inotify_fd is not None and self._backlog_bytes < _READ_AHEAD_BYTES:
            queued = self._checkpoint()
            if queued == 0:
                return
            try:
                raw = os.read(self._inotify_fd, 65536)
            except BlockingIOError:
                return
            if not raw:
                raise OSError("Verification watcher closed")
            base = self._consumed
            self._consumed += len(raw)
            self._backlog.append((base, raw))
            self._backlog_bytes += len(raw)
            self._register_early(base, raw)

    def _event_rel(self, wd: int, raw: bytes, name_start: int, name_end: int) -> Optional[str]:
        base_rel = self._wd_to_rel.get(wd)
        if base_rel is None:
            return None
        raw_name = raw[name_start:name_end].rstrip(b"\x00")
        name = os.fsdecode(raw_name).replace("\\", "/") if raw_name else ""
        rel = f"{base_rel}/{name}" if (base_rel and name) else (name or base_rel)
        return rel or None

    def _register_early(self, base: int, raw: bytes) -> None:
        if not self._recursive:
            return
        offset = 0
        limit = len(raw)
        while offset + 16 <= limit:
            wd, mask, _cookie, name_len = struct.unpack_from("<iIII", raw, offset)
            event_start = base + offset
            name_start = offset + 16
            offset = name_start + name_len
            if offset > limit:
                return  # 순서대로 처리할 때 실패로 닫는다
            if not (mask & self._IN_ISDIR) or not (mask & (self._IN_CREATE | self._IN_MOVED_TO)):
                continue
            rel = self._event_rel(wd, raw, name_start, offset)
            if rel is not None and self._allowed(rel):
                self._early[event_start] = self._register_new_dir(rel, event_start, bool(mask & self._IN_CREATE))

    def _register_new_dir(self, rel: str, event_start: int, created: bool) -> tuple[str, float, bool, float, bool]:
        """새 폴더 알림 하나를 등록한다. (rel, 감시를 건 시각, 걸렸는가, 알림이 생긴 시각의 하한, 감사 훅이 봤는가)."""
        born_by, born_by_wall = self._born_by(event_start)
        born_after = self._born_after(event_start)
        audited = self._is_audited(rel)
        watched_at, registered = self._register_tree(
            self._dir / Path(*PurePosixPath(rel).parts),
            rel,
            report_existing=True,
            appeared_rt_ns=born_by_wall,
            created=created,
        )
        # 감시가 늦게 걸린 폴더는 그 사이 생겼다 지워진 파일을 볼 수 없다.
        if self._on_late is not None and watched_at - born_by > _LATE_WATCH_SECONDS:
            self._worker.put(self._on_late, rel)
        # 등록 직후 큐 끝을 기록한다. 이 뒤에 들어온 삭제 알림은 감시를 건 뒤의 일로 가려지고
        # (`_check_unwatched_removal`), 폴더 수백 개로 등록을 붙잡는 동안 생긴 알림의 시각도 좁혀진다.
        self._checkpoint()
        return rel, watched_at, registered, born_after, audited

    def _check_unwatched_removal(self, rel: str, event_start: int) -> None:
        """감시를 걸기 전에 지워졌거나 옮겨 나간 새 폴더(같은 이름의 앞선 폴더 포함)는 안의 일을 알 수 없다.

        사라진 폴더는 생성 시각을 읽을 수 없으므로 알림 기록으로 잰다. 감시 없이 있었던 시간의 상한 — 생성 알림이
        큐에 없던 마지막 기록부터, 감시를 걸려 한 때와 삭제 알림이 큐에 이미 있던 첫 기록 중 이른 쪽까지 — 이
        `_LATE_VANISHED_WATCH_SECONDS` 를 넘었으면 실패다. 기록은 쉬는 동안(`_IDLE_CHECKPOINT_MS`)과 새 폴더를
        등록할 때마다 남기므로, 우리가 늦게 읽은 시간은 상한을 키울 뿐 숨기지 못한다.
        """
        birth = self._dir_births.pop(rel, None)
        if birth is None or self._on_late is None:
            return
        born_after, attempted_at, registered = birth
        removed_after = self._queued_before[1] if self._queued_before is not None else None
        if registered and removed_after is not None and removed_after >= attempted_at:
            return  # 감시를 건 뒤에 지워졌다 — 그 사이의 일은 감시가 받았다
        # 감시 전에 지워졌거나(같은 이름으로 다시 만든 폴더에 감시가 걸린 경우 포함) 앞뒤를 가릴 수 없다.
        # 감시 없이 있던 시간은 감시를 걸려 한 때에서 끝났거나(그 뒤는 감시가 받았다) 삭제 알림 전에 끝났다.
        unwatched_until = min(attempted_at, self._born_by(event_start)[0])
        if unwatched_until - born_after > _LATE_VANISHED_WATCH_SECONDS:
            self._worker.put(self._on_late, rel)

    def _drain(self) -> None:
        self._read_queued()
        while self._backlog:
            base, raw = self._backlog.popleft()
            self._backlog_bytes -= len(raw)
            self._process_chunk(base, raw)
            if not self._backlog:
                self._read_queued()

    def _process_chunk(self, chunk_base: int, raw: bytes) -> None:
        offset = 0
        limit = len(raw)
        handled = 0
        while offset + 16 <= limit:
            handled += 1
            if handled % _PRIORITY_CHECK_EVENTS == 0:
                self._read_queued()
            event_start = chunk_base + offset
            wd, mask, _cookie, name_len = struct.unpack_from("<iIII", raw, offset)
            name_start = offset + 16
            name_end = name_start + name_len
            if name_end > limit:
                raise OSError("Incomplete verification notification")
            offset = name_end
            early = self._early.pop(event_start, None)
            while self._queued_by and self._queued_by[0][0] <= event_start:
                self._queued_before = self._queued_by.popleft()
            if mask & self._IN_Q_OVERFLOW:
                if self._on_overflow is not None:
                    self._on_overflow()
                continue
            base_rel = self._wd_to_rel.get(wd)
            if mask & self._IN_IGNORED:
                self._wd_to_rel.pop(wd, None)
            if base_rel == "" and mask & (self._IN_DELETE_SELF | self._IN_MOVE_SELF | self._IN_IGNORED):
                raise OSError("Verification root watch lost")
            if base_rel is None:
                continue
            # IN_IGNORED 로 방금 지운 감시도 그 폴더 이름으로 보고한다(위에서 읽어 둔 base_rel).
            raw_name = raw[name_start:name_end].rstrip(b"\x00")
            name = os.fsdecode(raw_name).replace("\\", "/") if raw_name else ""
            rel = f"{base_rel}/{name}" if (base_rel and name) else (name or base_rel)
            if not rel:
                continue
            created = bool(mask & (self._IN_CREATE | self._IN_MOVED_TO))
            if mask & self._IN_ISDIR:
                if self._recursive and created and self._allowed(rel):
                    # 먼저 걸어 둔 감시를 쓴다. 그 사이 상위 폴더 이름이 바뀌었으면 지금 이름으로 다시 건다.
                    if early is None or early[0] != rel:
                        early = self._register_new_dir(rel, event_start, bool(mask & self._IN_CREATE))
                    _rel, attempted_at, registered, born_after, audited = early
                    if not audited:
                        self._dir_births[rel] = (born_after, attempted_at, registered)
                if mask & (self._IN_DELETE | self._IN_MOVED_FROM):
                    self._check_unwatched_removal(rel, event_start)
                    if self._on_dir_event is not None:
                        self._worker.put(self._on_dir_event, rel)
            else:
                # 폴더 링크는 IN_ISDIR 없이 온다. 대상은 지금 읽어 두고 판정은 일꾼에게 맡긴다.
                # 읽기 전에 사라진 항목은 종류를 모르므로 이름 · 위치만으로 판정한다(대상 None).
                if created and self._on_link is not None and self._allowed(rel):
                    vanished, target = _read_link(self._dir / Path(*PurePosixPath(rel).parts))
                    if target is not None or vanished:
                        self._worker.put(self._on_link, rel, target)
                self._worker.put(self._on_rel_path, rel)

    def _run(self) -> None:
        try:
            self._start_rt_ns = time.time_ns()
            self._start_mono = time.monotonic()
            self._register_tree(self._dir, "", report_existing=False)
            poller = select.poll()
            poller.register(self._inotify_fd, select.POLLIN)
            poller.register(self._wake_r, select.POLLIN)
            self._armed = True
            self._ready.set()
            while True:
                # 쉬는 동안에도 기록을 남겨 다음 알림이 생긴 시각의 하한을 좁혀 둔다(`_born_after`).
                events = dict(poller.poll(_IDLE_CHECKPOINT_MS))
                if any(mask & (select.POLLERR | select.POLLHUP | select.POLLNVAL) for mask in events.values()):
                    raise OSError("Verification watcher lost")
                # 종료 직전 커널 큐에 남아 있는 마지막 이벤트까지 비운 뒤 빠져나간다.
                self._drain()
                if self._wake_r in events:
                    break
        except Exception:  # noqa: BLE001 — 감시 공백이 생기면 해당 판정을 신뢰하지 않는다
            self._armed = False
            if self._on_overflow is not None:
                self._on_overflow()
        finally:
            self._ready.set()
            for attr in ("_inotify_fd", "_wake_r", "_wake_w"):
                fd = getattr(self, attr, None)
                setattr(self, attr, None)
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass

    def stop(self) -> None:
        global _linux_active_watches
        with self._stop_lock:
            if self._stopped:
                return
            self._stopped = True
            wake_w = self._wake_w
        if wake_w is not None:
            try:
                os.write(wake_w, b"x")
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            if self._thread.is_alive() and self._on_overflow is not None:
                self._on_overflow()
            self._thread = None
        with _linux_audit_lock:
            _linux_active_watches = tuple(w for w in _linux_active_watches if w is not self)
        # 감시 스레드가 넘긴 분류를 모두 마친 뒤에야 판정을 낸다.
        if not self._worker.stop(timeout=_WORKER_DRAIN_SECONDS) and self._on_overflow is not None:
            self._on_overflow()


class ProtectedMutationMonitor:
    """평가자 실행 중 보호 기준선 파일이 일시 변경 후 원복(edit-then-revert)되는지 감시한다."""

    def __init__(
        self,
        structure: dict[str, Any],
        *,
        active_items: list[dict[str, Any]],
        workspace: Optional[Path] = None,
        worktrees: Optional[Mapping[str, str]] = None,
        registry_dir: Optional[Path] = None,
        data_root: Optional[Path] = None,
    ) -> None:
        self._structure = structure
        self._decl = declared_spec(structure)
        self._active_items = list(active_items)
        self._workspace = Path(workspace) if workspace is not None else None
        self._worktrees = {k: Path(v) for k, v in (worktrees or {}).items() if isinstance(v, str) and v}
        self._registry_dir = Path(registry_dir) if registry_dir is not None else storage.registry_dir()
        self._data_root = Path(data_root) if data_root is not None else storage.root()
        self._lock = threading.Lock()
        self._watchers: list[Any] = []
        self._pre_stats: dict[str, Optional[tuple[int, int, int, int]]] = {}
        # 평가 중 새로 생긴 폴더 링크(표시 이름 -> (상대 경로, 대상)). 끝날 때 대상을 다시 본다.
        self._links: dict[str, tuple[str, str]] = {}
        self.mutated_paths: set[str] = set()

    def _tracked_files(self) -> dict[str, Path]:
        out: dict[str, Path] = {}
        ws_resolved: Optional[Path] = None
        if self._workspace is not None:
            try:
                ws_resolved = self._workspace.resolve()
            except OSError:
                ws_resolved = None
        distinct_worktrees: list[tuple[str, Path]] = []
        for wn, wt in sorted(self._worktrees.items()):
            try:
                if ws_resolved is not None and wt.resolve() == ws_resolved:
                    continue
            except OSError:
                pass
            distinct_worktrees.append((wn, wt))

        for it in self._active_items:
            kind = it.get("kind")
            rel = str(it.get("path") or "")
            if kind == "workspace_file" and rel:
                rel_parts = PurePosixPath(rel).parts
                if self._workspace is not None:
                    out[f"ws:{rel}"] = self._workspace / Path(*rel_parts)
                # 기준선과 동일한 worktree 사본은 active_items 에 worktree_file 로 실리지 않으므로 여기서 함께 추적한다
                for wn, wt in distinct_worktrees:
                    out[f"wt:{wn}:{rel}"] = wt / Path(*rel_parts)
            elif kind == "worktree_file" and rel:
                wn = str(it.get("worktree_node") or "")
                wt = self._worktrees.get(wn)
                if wt is not None:
                    out[f"wt:{wn}:{rel}"] = wt / Path(*PurePosixPath(rel).parts)
            elif kind == "eval" and isinstance(it.get("id"), str) and "/" not in it["id"]:
                p = safepath.child(self._registry_dir / "evals", it["id"] + ".json")
                if p is not None:
                    out[f"eval:{it['id']}"] = p
            elif kind == "skill_checks" and isinstance(it.get("id"), str) and "/" not in it["id"]:
                p = safepath.child(self._registry_dir / "skills", it["id"])
                if p is not None:
                    out[f"skill:{it['id']}"] = p
            elif kind == "guardrails":
                out["guardrails"] = self._data_root / "config" / "guardrails.json"
        # 평가자의 role_file · soul · rubric 파일도 추적한다
        graph = self._structure.get("graph") if isinstance(self._structure.get("graph"), dict) else {}
        eval_set = set(evaluator_node_ids(self._structure))
        for node in graph.get("nodes") or []:
            if not isinstance(node, dict) or node.get("id") not in eval_set:
                continue
            nid = str(node["id"])
            for field_name, folder in (("role_file", "prompts"), ("soul", "souls"), ("rubric", "rubrics")):
                val = node.get(field_name)
                if isinstance(val, str) and val.strip():
                    p = safepath.child(self._registry_dir / folder, val.strip())
                    if p is not None:
                        out[f"{folder}:{nid}:{val.strip()}"] = p
        return out

    def _watched_registry_rels(self) -> set[str]:
        """이 실행의 검증 기준선에 실제로 연결된 레지스트리 상대 경로 집합만 추린다."""
        rels: set[str] = set()

        def _add(folder: str, name: Any) -> None:
            if not isinstance(name, str):
                return
            clean = name.strip()
            if not clean or "/" in clean or "\\" in clean:
                return
            if safepath.child(self._registry_dir / folder, clean) is not None:
                rels.add(f"{folder}/{clean}")

        for it in self._active_items:
            kind = it.get("kind")
            if kind == "eval" and isinstance(it.get("id"), str) and "/" not in it["id"]:
                _add("evals", it["id"] + ".json")
            elif kind == "skill_checks" and isinstance(it.get("id"), str) and "/" not in it["id"]:
                _add("skills", it["id"])

        for eid in self._decl.get("evals") or []:
            _add("evals", eid + ".json")

        graph = self._structure.get("graph") if isinstance(self._structure.get("graph"), dict) else {}
        nodes = {
            n["id"]: n for n in (graph.get("nodes") or [])
            if isinstance(n, dict) and isinstance(n.get("id"), str)
        }
        eval_nodes = evaluator_node_ids(self._structure)
        eval_set = set(eval_nodes)
        for node in nodes.values():
            for field_name in ("evals", "agent_evals"):
                for eid in node.get(field_name) or []:
                    if isinstance(eid, str) and eid.strip():
                        _add("evals", eid.strip() + ".json")
            ctx = node.get("repository_context") if isinstance(node.get("repository_context"), dict) else {}
            for ev in ctx.get("evals") or []:
                if isinstance(ev, dict) and isinstance(ev.get("id"), str) and "/" not in ev["id"]:
                    _add("evals", ev["id"].strip() + ".json")

        skill_holder_ids = eval_nodes if eval_nodes else list(nodes.keys())
        for nid in skill_holder_ids:
            node = nodes.get(nid) or {}
            for field_name in ("skills", "agent_skills"):
                for sf in node.get(field_name) or []:
                    _add("skills", sf)
            ctx = node.get("repository_context") if isinstance(node.get("repository_context"), dict) else {}
            for sk in ctx.get("skills") or []:
                if isinstance(sk, dict) and isinstance(sk.get("id"), str) and "/" not in sk["id"]:
                    _add("skills", sk["id"])

        for nid in eval_set:
            node = nodes.get(nid) or {}
            for field_name, folder in (("role_file", "prompts"), ("soul", "souls"), ("rubric", "rubrics")):
                _add(folder, node.get(field_name))
        return rels

    def _record_mutation(self, label: str) -> None:
        with self._lock:
            self.mutated_paths.add(label)

    def _start_dir_watcher(
        self,
        root_path: Path,
        on_rel: Callable[[str], None],
        *,
        recursive: bool = True,
        dir_filter: Optional[Callable[[str], bool]] = None,
        on_dir_event: Optional[Callable[[str], None]] = None,
        on_link: Optional[Callable[[str, Optional[str]], None]] = None,
        on_late: Optional[Callable[[str], None]] = None,
        overflow_label: str = "watcher_overflow",
    ) -> None:
        if os.name == "nt":
            w: Any = _WinDirWatcher(root_path, on_rel)
            if on_dir_event is not None:
                folders = _WinDirWatcher(
                    root_path,
                    on_rel,
                    directories=True,
                    dir_filter=dir_filter,
                    on_dir_event=on_dir_event,
                    on_link=on_link,
                )
                self._watchers.append(folders)
                if not folders.start():
                    raise BaselineCollectionError(
                        "baseline_monitor_unavailable", "Could not fully monitor protected verification directories",
                    )
        elif sys.platform.startswith("linux"):
            w = _LinuxInotifyWatcher(
                root_path,
                on_rel,
                recursive=recursive,
                dir_filter=dir_filter,
                on_dir_event=on_dir_event,
                on_link=on_link,
                on_late=on_late,
                on_overflow=lambda: self._record_mutation(overflow_label),
            )
        else:
            return
        self._watchers.append(w)
        if not w.start():
            raise BaselineCollectionError(
                "baseline_monitor_unavailable", "Could not fully monitor protected verification inputs",
            )

    def start(self) -> None:
        tracked = self._tracked_files()
        self._pre_stats = {k: _stat_tuple(p) for k, p in tracked.items()}
        if os.name != "nt" and not sys.platform.startswith("linux"):
            return
        seen_roots: set[str] = set()
        norm_key = (lambda p: str(p.resolve()).lower()) if os.name == "nt" else (lambda p: str(p.resolve()))

        def _ws_dir_allowed(rel_dir: str) -> bool:
            if not rel_dir or _is_secret_path(rel_dir):
                return False
            parts = PurePosixPath(rel_dir).parts
            if ".git" in parts or any(seg.lower() in _SECRET_DIR_NAMES for seg in parts):
                return False
            if any(seg in _SKIP_DIRS for seg in parts):
                return _dir_explicitly_declared_for_spec(rel_dir, self._decl)
            return True

        def _watch_ws(root_path: Path, prefix: str) -> None:
            try:
                key = norm_key(root_path)
            except OSError:
                return
            if key in seen_roots or not root_path.is_dir():
                return
            seen_roots.add(key)
            # 이동·복원된 트리 안의 파일 메타데이터는 그대로일 수 있다.
            ancestors = {
                (parent.as_posix().casefold() if os.name == "nt" else parent.as_posix())
                for it in self._active_items
                if it.get("kind") in ("workspace_file", "worktree_file") and it.get("sha256") != "absent"
                for parent in PurePosixPath(it["path"]).parents if parent != PurePosixPath(".")
            }

            def _on_rel(rel: str) -> None:
                if _path_matches_declared_or_auto(rel, self._decl):
                    self._record_mutation(f"{prefix}{rel}")

            def _on_dir(rel_dir: str) -> None:
                name = rel_dir.casefold() if os.name == "nt" else rel_dir
                if name in ancestors or _is_protected_dir_rel(rel_dir, self._decl):
                    self._record_mutation(f"{prefix}{rel_dir}")

            def _on_link(rel_link: str, target: Optional[str]) -> None:
                # 링크 폴더는 하위 트리 감시 밖이다. 보호 영역을 바꿀 수 있는 링크만 막고, 무해한 링크는
                # 대상을 기억해 두었다가 끝날 때 다시 본다(만든 뒤에 대상 쪽을 채우는 경우).
                if _link_exposes_protected(rel_link, target, self._decl):
                    self._record_mutation(f"{prefix}{rel_link}")
                elif target:
                    with self._lock:
                        self._links[f"{prefix}{rel_link}"] = (rel_link, target)

            def _on_late(rel_dir: str) -> None:
                self._record_mutation(f"{prefix}{rel_dir}")

            self._start_dir_watcher(
                root_path,
                _on_rel,
                recursive=True,
                dir_filter=_ws_dir_allowed,
                on_dir_event=_on_dir,
                on_link=_on_link,
                on_late=_on_late,
                overflow_label=f"{prefix}inotify_overflow",
            )

        if self._workspace is not None:
            _watch_ws(self._workspace, "")
        for wn, wt in sorted(self._worktrees.items()):
            _watch_ws(wt, f"wt:{wn}:")

        # 이 실행이 실제로 참조하는 레지스트리(evals/skills/souls/rubrics/prompts) 파일만 정밀 감시한다
        watched_reg_rels = self._watched_registry_rels()
        if watched_reg_rels and self._registry_dir.is_dir():
            try:
                rkey = norm_key(self._registry_dir)
            except OSError:
                rkey = ""
            if rkey and rkey not in seen_roots:
                seen_roots.add(rkey)
                # Windows 는 대소문자를 가리지 않으므로 이름을 접어 비교한다(`Evals` 를 들여와도 같은 폴더다).
                fold = (lambda value: value.casefold()) if os.name == "nt" else (lambda value: value)
                watched_keys = {fold(r) for r in watched_reg_rels}
                watched_folders = {fold(PurePosixPath(r).parts[0]) for r in watched_reg_rels}

                def _reg_clean(rel: str) -> str:
                    return rel.replace("\\", "/").strip("/")

                def _reg_key(rel: str) -> str:
                    return fold(_reg_clean(rel))

                def _on_reg(rel: str) -> None:
                    if _reg_key(rel) in watched_keys:
                        self._record_mutation(f"registry/{_reg_clean(rel)}")

                def _on_reg_dir(rel_dir: str) -> None:
                    # 감시 대상 폴더(또는 그 조상)를 옮기거나 지우면 안의 평가 정의가 통째로 바뀔 수 있다.
                    key = _reg_key(rel_dir)
                    if key in watched_keys or any(w.startswith(key + "/") for w in watched_keys):
                        self._record_mutation(f"registry/{_reg_clean(rel_dir)}")

                self._start_dir_watcher(
                    self._registry_dir,
                    _on_reg,
                    recursive=True,
                    dir_filter=lambda rel_dir: _reg_key(rel_dir) in watched_folders,
                    on_dir_event=_on_reg_dir,
                    on_link=lambda rel_link, _target: _on_reg_dir(rel_link),
                    on_late=_on_reg_dir,
                    overflow_label="registry/inotify_overflow",
                )

        cfg_dir = self._data_root / "config"
        if cfg_dir.is_dir():
            try:
                ckey = norm_key(cfg_dir)
            except OSError:
                ckey = ""
            if ckey and ckey not in seen_roots:
                seen_roots.add(ckey)

                def _on_cfg(rel: str) -> None:
                    clean = rel.replace("\\", "/").lstrip("/")
                    if clean.lower() == "guardrails.json":
                        self._record_mutation("config/guardrails.json")

                self._start_dir_watcher(
                    cfg_dir,
                    _on_cfg,
                    recursive=False,
                    overflow_label="config/inotify_overflow",
                )

    def stop(self) -> bool:
        for w in self._watchers:
            try:
                w.stop()
            except Exception:  # noqa: BLE001
                self._record_mutation("watcher_stop_failed")
        self._watchers.clear()
        # 무해했던 링크도 대상 쪽에 나중에 보호 파일을 채웠을 수 있다.
        with self._lock:
            links = list(self._links.items())
            self._links.clear()
        for label, (rel_link, target) in links:
            try:
                exposed = _symlink_dir_has_protected_descendant(Path(target), rel_link, self._decl)
            except Exception:  # noqa: BLE001 — 대상을 다시 볼 수 없으면 판정을 믿지 않는다
                exposed = True
            if exposed:
                self._record_mutation(label)
        tracked = self._tracked_files()
        post_stats = {k: _stat_tuple(p) for k, p in tracked.items()}
        for k, pre_val in self._pre_stats.items():
            if post_stats.get(k) != pre_val:
                self._record_mutation(k)
        with self._lock:
            return bool(self.mutated_paths)
