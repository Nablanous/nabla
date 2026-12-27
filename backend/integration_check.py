"""run 이 끝날 때의 통합 기록(D619) - 노드마다의 worktree 를 합치면 충돌하는가(`merge`)와 노드가 보고한 시험 결과(`tests`).

Tasks 상세의 Code (b) `Integration and checks`(D590 · tasks-tab PRD §5.5)가 run.json 의 `integration` 칸을 읽는데 그것을 쓰는 쪽이 없었다. 러너가 run.json 을 쓰기
직전에 이것을 부른다(`TeamRunner.run`). 모양은 소비자가 정한 그대로다 - `{merge: {state, conflicts[]}, tests: {state, failed[]}}`(목록은 글자들 - 화면이 잇는다).

**merge.** `workspace.mode: worktree` 노드가 둘 이상 파일을 바꿨을 때만 잰다. 노드의 worktree 마다 지금 모습(커밋 + 커밋하지 않은 변경 + 새 파일)을 떠 있는 커밋으로 만들고
(임시 색인 `GIT_INDEX_FILE` · 파일은 `hash-object --no-filters` - 작업 트리 · 노드의 색인 · 브랜치 · ref 를 건드리지 않는다, 남는 것은 가비지 수집될 개체뿐이다), 노드 차례로
`git merge-tree --write-tree` 로 합친다. 충돌한 노드는 합친 결과에 넣지 않고 다음 노드를 잰다 - 충돌 파일과 그 파일을 먼저 바꾼 노드를 적는다. 실제 병합 · 브랜치 이동은 없다
(Nabla 는 병합하지 않는다 - D590 비목표). git 은 러너의 다른 git 호출과 같은 위생(`clean_env` · fsmonitor 끔)으로 부른다.

**tests.** 노드의 마지막 실행 출력이 JSON 이고 최상위에 `tests: {"state": "passed" | "failed", "failed": ["이름", ...]}` 를 실으면 모은다 - 시험을 돌린 노드가 그 결과를
구조로 보고하는 계약이다(Nabla 가 시험 명령을 새로 돌리지 않는다). 하나라도 `failed` 면 `failed`, 아니면 `passed`. 보고한 노드가 없으면 칸이 없다.

실패는 run 을 막지 않는다 - git 이 없거나 틀리면 `merge.state: "not_checked"` 와 까닭 한 낱말이다.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

MAX_CHANGED_FILES = 2000     # 노드 하나에서 이보다 많이 바뀌면 재지 않는다(not_checked · too_many_changes) - 한 번의 run 끝에 쓰는 시간을 묶는다
MAX_FILE_BYTES = 20_000_000  # 이보다 큰 새 · 바뀐 파일이 있으면 재지 않는다(too_large)
LIST_MAX = 50                # 기록에 싣는 파일 · 시험 이름의 수
NAME_CHARS = 200
_GIT_TIMEOUT = 30
_IDENT = {"GIT_AUTHOR_NAME": "Nabla", "GIT_AUTHOR_EMAIL": "integration-check@nabla.invalid",
          "GIT_COMMITTER_NAME": "Nabla", "GIT_COMMITTER_EMAIL": "integration-check@nabla.invalid"}


class _Unchecked(Exception):
    """이 run 의 병합은 잴 수 없다 - `reason` 낱말 하나."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _env(extra: Optional[Mapping[str, str]] = None) -> dict[str, str]:
    from backend.executor.adapters.cli_common import clean_env

    env = dict(clean_env())
    env.update(_IDENT)
    env.pop("GIT_INDEX_FILE", None)
    if extra:
        env.update(extra)
    return env


def _git(path: Path, *args: str, env: Optional[Mapping[str, str]] = None, ok: tuple[int, ...] = (0,), data: Optional[bytes] = None) -> tuple[int, bytes]:
    from backend._winexec import NO_WINDOW
    from backend.workspace import own_git

    try:
        r = subprocess.run(["git", "-C", str(path), *own_git(*args), *args], capture_output=True, input=data,
                           timeout=_GIT_TIMEOUT, env=_env(env), creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        raise _Unchecked("git_unavailable") from None
    if r.returncode not in ok:
        raise _Unchecked("git_failed")
    return r.returncode, r.stdout


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace").strip()


def _cut(name: str) -> str:
    name = " ".join(str(name).split())
    return name if len(name) <= NAME_CHARS else name[:NAME_CHARS - 1] + "…"


def _changes(path: Path) -> list[tuple[str, str]]:
    """worktree 의 HEAD 대비 바뀐 파일 - `(상태 낱자, 경로)`. 이름 바꾸기는 지움 + 새 파일로 읽는다(`--no-renames`). 무시되는 파일(`.nabla/` 의 산출물)은 들지 않는다."""
    _, raw = _git(path, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    out = []
    for entry in raw.split(b"\0"):
        if len(entry) < 4:
            continue
        code, name = entry[:2].decode("ascii", errors="replace"), entry[3:].decode("utf-8", errors="surrogateescape")
        out.append(("D" if "D" in code else "M", name))
    return out


def snapshot(path: Path, *, index_dir: Path) -> Optional[str]:
    """worktree 의 지금 모습을 담은 떠 있는 커밋(부모는 그 worktree 의 HEAD) - 커밋하지 않은 변경이 없으면 HEAD 그대로. 바뀐 것이 없으면(HEAD 가 갈라진 자리와 같아도) 호출자가 가린다."""
    _, head_raw = _git(path, "rev-parse", "--verify", "HEAD^{commit}")
    head = _text(head_raw)
    changes = _changes(path)
    if not changes:
        return head
    if len(changes) > MAX_CHANGED_FILES:
        raise _Unchecked("too_many_changes")
    index = {"GIT_INDEX_FILE": str(index_dir / f"index-{os.getpid()}-{abs(hash(str(path)))}")}
    _git(path, "read-tree", head, env=index)
    adds: list[str] = []
    for code, name in changes:
        if code == "D":
            _git(path, "update-index", "--force-remove", "--", name, env=index)
            continue
        fp = path / name
        try:
            if fp.is_symlink() or not fp.is_file():
                continue                                   # 링크 · 하위 모듈 · 폴더는 HEAD 의 판 그대로 둔다
            if fp.stat().st_size > MAX_FILE_BYTES:
                raise _Unchecked("too_large")
        except OSError:
            continue
        adds.append(name)
    if adds:
        # `--no-filters` - 저장소에 걸린 clean 필터(LFS 같은 명령)를 부르지 않는다. 파일 모드는 HEAD 의 것(새 파일은 일반 파일)이다
        _, oids = _git(path, "hash-object", "--no-filters", "-w", "--stdin-paths", data="\n".join(adds).encode("utf-8"))
        hashed = _text(oids).split()
        if len(hashed) != len(adds):
            raise _Unchecked("git_failed")
        modes: dict[str, str] = {}
        for start in range(0, len(adds), 200):
            _, tree = _git(path, "ls-tree", "-z", head, "--", *adds[start:start + 200])
            for row in tree.split(b"\0"):
                meta, _, name = row.partition(b"\t")
                if meta:
                    modes[name.decode("utf-8", errors="surrogateescape")] = meta.split(b" ", 1)[0].decode("ascii")
        info = "".join(f"{modes[n] if modes.get(n) in ('100644', '100755') else '100644'} {oid} 0\t{n}\0" for n, oid in zip(adds, hashed))
        _git(path, "update-index", "--add", "-z", "--index-info", env=index, data=info.encode("utf-8", errors="surrogateescape"))
    _, tree_raw = _git(path, "write-tree", env=index)
    _, commit = _git(path, "commit-tree", _text(tree_raw), "-p", head, "-m", "Nabla integration check")
    return _text(commit)


def merge_check(repo: Path, worktrees: Mapping[str, str], bases: Mapping[str, str], order: Iterable[str]) -> Optional[dict[str, Any]]:
    """노드 worktree 들을 차례로 합쳐 본 기록. 바뀐 노드가 둘보다 적으면 None(합칠 것이 없다)."""
    try:
        with tempfile.TemporaryDirectory(prefix="nabla-integration-") as tmp:
            snaps: list[tuple[str, str]] = []
            for nid in order:
                wt = worktrees.get(nid)
                if not wt or not Path(wt).is_dir():
                    continue
                snap = snapshot(Path(wt), index_dir=Path(tmp))
                base = bases.get(nid)
                if snap and snap != base:
                    snaps.append((nid, snap))
            if len(snaps) < 2:
                return None
            acc_node, acc = snaps[0]
            merged = [acc_node]
            conflicts: list[str] = []
            pairs: list[dict[str, Any]] = []
            for nid, snap in snaps[1:]:
                code, out = _git(repo, "merge-tree", "--write-tree", "--no-messages", "--name-only", acc, snap, ok=(0, 1))
                lines = [ln for ln in _text(out).splitlines() if ln.strip()]
                if code == 0 and lines:
                    _, commit = _git(repo, "commit-tree", lines[0], "-p", acc, "-p", snap, "-m", "Nabla integration check")
                    acc = _text(commit)
                    merged.append(nid)
                    continue
                files = sorted(set(lines[1:]))
                for name in files:
                    if name not in conflicts and len(conflicts) < LIST_MAX:
                        conflicts.append(_cut(name))
                pairs.append({"node": nid, "with": list(merged), "files": [_cut(f) for f in files[:LIST_MAX]]})
            return {"state": "conflicts" if pairs else "clean", "conflicts": conflicts, "nodes": [n for n, _ in snaps], "pairs": pairs[:LIST_MAX]}
    except _Unchecked as exc:
        return {"state": "not_checked", "conflicts": [], "reason": exc.reason}
    except OSError:
        return {"state": "not_checked", "conflicts": [], "reason": "scratch_unavailable"}


def tests_from(executions: Iterable[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
    """노드가 보고한 시험 결과를 모은다 - 노드마다 마지막 실행의 `output_parsed.tests` 하나. 보고가 없으면 None."""
    last: dict[str, Mapping[str, Any]] = {}
    for ex in executions:
        if isinstance(ex, Mapping) and isinstance(ex.get("node"), str):
            last[ex["node"]] = ex
    states: list[str] = []
    failed: list[str] = []
    nodes: list[str] = []
    for nid, ex in last.items():
        parsed = ex.get("output_parsed")
        report = parsed.get("tests") if isinstance(parsed, Mapping) else None
        if not isinstance(report, Mapping) or report.get("state") not in ("passed", "failed"):
            continue
        nodes.append(nid)
        states.append(report["state"])
        names = report.get("failed") if isinstance(report.get("failed"), list) else []
        for name in names:
            if isinstance(name, str) and name.strip() and len(failed) < LIST_MAX:
                cut = _cut(name)
                if cut not in failed:
                    failed.append(cut)
    if not nodes:
        return None
    return {"state": "failed" if "failed" in states else "passed", "failed": failed, "nodes": nodes}


def record(*, repo: Optional[Path], worktrees: Mapping[str, str], bases: Mapping[str, str], order: Iterable[str],
           executions: Iterable[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
    """run.json 의 `integration` 칸 - 잴 것이 없으면 None(키를 싣지 않는다, 옛 run 과 같은 모양)."""
    out: dict[str, Any] = {}
    if repo is not None and worktrees:
        merge = merge_check(repo, worktrees, bases, order)
        if merge is not None:
            out["merge"] = merge
    tests = tests_from(executions)
    if tests is not None:
        out["tests"] = tests
    return out or None
