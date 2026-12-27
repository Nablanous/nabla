"""설치본 데이터 뿌리의 씨앗 깔기와 판 병합(D147) — 셸이 `NABLA_SEED_DIR` 를 줄 때만 돈다(상주 · CLI · 테스트는 그대로).

씨앗은 `scripts/build_seed.py` 가 걸러 낸 `registry/` 와 `seed-manifest.json`(파일별 sha256, 내장 모델 행의 submodels)이다 —
출하 팀이 없어 `structures/` 는 싣지 않는다. 새 뿌리면 깔고, 표식(`nabla-root.json`)의 판이 코드보다 낮으면 병합 표대로 병합하고,
높으면 거절한다(serve 종료 코드 5). 옛 판이 깐 프리셋(`structures/presets/`)은 그 병합이 사본을 뜬 뒤 걷는다(`_merge_presets`).

- **씨앗은 쓰기 전에 확인한다.** 매니페스트의 파일이 다 있고 해시가 맞고 카탈로그가 읽혀야 뿌리에 손을 댄다.
- **표식 안에 매니페스트를 담는다.** 병합을 시작할 때 새 매니페스트를 표식의 `pending` 에 먼저 적고, 모든 파일 병합이 끝나면 한 번의
  원자 쓰기로 표식을 새 판으로 바꾼다 — 병합이 중간에 죽으면 다음 기동이(같은 판이든 다른 판이든) 두 매니페스트를 모두 "출하했던 것"
  으로 보고 다시 병합한다.
- **병합 전 사본은 한 번만 뜬다.** `backups/<옛 판>` 이 이미 있으면(앞 시도가 죽었다) 그것을 지킨다 — 표식이 아직 옛 판이므로 그 사본은
  이번 병합의 어떤 쓰기보다 먼저다. 사본은 다른 이름으로 다 뜬 뒤 옮겨 반쪽 폴더로 남지 않는다.
- **사용자 것은 덮지 않는다.** 스킬 같은 문서는 출하했던 해시와 같을 때만(손대지 않았을 때만) 새 판으로 바꾸고, 사용자가 지운 출하
  문서는 되살리지 않는다. 사용자 모델 행 · 저장한 팀 · 설정 · 로스터 · `runs/` 는 바꾸지 않는다(불변식 5). 뿌리 안의 링크 · 정션은
  따라가지 않는다.
- **새 판 뿌리는 거절한다.** 옛 코드의 설정 저장은 새 키를 지우고, 닫힌 스키마는 새 판이 저장한 팀을 거절한다(마스터 플랜 4-8).

병합 표의 까닭은 D147 이다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import time
from pathlib import Path
from typing import Any, Optional

from backend import atomic_io, design_assistant, filelock, hostpath, safepath

MARKER = "nabla-root.json"
MANIFEST = "seed-manifest.json"
LOCK = "bootstrap.lock"
LOG = "bootstrap.log"
KEEP_BACKUPS = 2
#: 삼자 비교로 병합하는 문서 폴더 — 사용자가 고칠 수 있는 것들
DOC_KINDS = ("skills", "souls", "rubrics", "prompts")
#: 문서처럼 삼자 비교하는 낱개 파일 — 사람이 별칭을 더할 수 있다(별칭 표) · 종량 모델의 출력 상한을 재서 저장한다(상한 증거 표, D835)
DOC_FILES = ("registry/benchmark_aliases.json", "registry/spend_bounds.json")
#: 뿌리에서 이어받는 하네스 칸 — 옛 카탈로그에 남은 실측과 사람이 쓴 명령 덮어쓰기
CARRIED_HARNESS_FIELDS = ("headless", "measured", "measured_on", "command_override")
#: 병합이 바꿀 수 있는 것 — 병합 전 사본은 이것만 뜬다(설정 · `mcp.json` · 로스터 · 저장한 팀은 병합이 바꾸지 않으므로 사본을
#: 늘리지 않는다 — `mcp.json` 에는 토큰이 들 수 있다)
BACKUP_PATHS = ("structures/presets", "registry/models.json", "registry/harnesses.json", *DOC_FILES,
                *(f"registry/{k}" for k in DOC_KINDS))
_SUBMODEL_ERRORS = ("submodels", "retiring model", "default model")
#: 판 문자열 — 앞의 숫자 묶음과 꼬리(시험판 · post · dev 표지, `+` 뒤의 로컬 판)
_VERSION = re.compile(r"\s*v?(\d+(?:\.\d+)*)(.*)", re.IGNORECASE | re.DOTALL)
#: 백업 폴더 이름으로 쓸 수 있는 판 — 숫자로 시작하고 영숫자로 끝나는 것만. `.` · `..` 같은 경로 조각, `CON` 같은 Windows 장치
#: 이름, 끝의 점(Windows 가 떼어 이름이 겹친다)은 모두 `unknown` 이 된다
_BACKUP_NAME = re.compile(r"[0-9](?:[0-9A-Za-z._+-]{0,62}[0-9A-Za-z])?")
#: 이 코드의 체크아웃(설치본이면 `resources/app`) — 씨앗을 깔면 안 되는 자리
CODE_DIR = Path(__file__).resolve().parents[1]


class RootNewerError(RuntimeError):
    """데이터 뿌리가 이 코드보다 새 판에서 쓰였다 — 병합하지 않고 기동을 거절한다."""

    def __init__(self, root_version: str, app_version: str):
        super().__init__(f"this data folder was last used by Nabla {root_version}, which is newer than {app_version}")
        self.root_version = root_version
        self.app_version = app_version


class SeedError(ValueError):
    """씨앗 폴더나 매니페스트가 쓸 수 없는 모양이다(설치가 깨졌다 — 다시 설치하면 고쳐진다)."""


def version_key(v: Any) -> tuple:
    """판 비교 열쇠 — (숫자 묶음, 단계, 꼬리). 숫자 묶음은 끝의 0 을 떼고(`0.3` == `0.3.0`), 단계는 dev < 시험판(rc · beta …)
    < 정식 < post 이며, `+` 뒤의 로컬 판은 보지 않는다. 읽을 수 없는 판은 가장 낮다(`version.FALLBACK` 의 `0+unknown` 도 `0` 이다)."""
    m = _VERSION.fullmatch(str(v or ""))
    if not m:
        return ((0,), -1, ())
    nums = [int(x) for x in m.group(1).split(".")]
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()
    tail = m.group(2).split("+", 1)[0].strip(" .-_").lower()
    stage = 2 if not tail else 3 if tail.startswith("post") else 0 if tail.startswith("dev") else 1
    parts = tuple((0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.findall(r"\d+|[a-z]+", tail))
    return (tuple(nums), stage, parts)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _read_json(p: Path) -> Any:
    return json.loads(Path(p).read_text(encoding="utf-8"))


def read_marker(root: Path) -> Optional[dict]:
    try:
        doc = _read_json(Path(root) / MARKER)
    except (OSError, ValueError):
        return None
    ok = isinstance(doc, dict) and isinstance(doc.get("app_version"), str) and doc["app_version"].strip()
    return doc if ok else None


def root_newer_than(root: Path, app_version: str) -> Optional[str]:
    """표식의 판이 코드보다 새 판이면 그 판, 아니면 None. serve 가 바인드 전에 부른다."""
    marker = read_marker(root)
    if marker and version_key(marker["app_version"]) > version_key(app_version):
        return str(marker["app_version"])
    return None


def root_problem(root: Path) -> Optional[str]:
    """씨앗을 깔면 안 되는 뿌리면 그 까닭 — 코드 체크아웃 자신(`NABLA_ROOT` 없이 뜬 개발 서버)이나 git 체크아웃. 셸은 늘 따로 된
    데이터 폴더를 준다. 개발 셸에 `NABLA_SEED_DIR` 가 새어 들어와도 레포의 추적 파일(카탈로그 기본 모델 등)을 바꾸지 않게 한다."""
    try:
        r = Path(root).resolve()
    except OSError:
        return None
    if r == CODE_DIR:
        return "the data folder is the code checkout itself (set NABLA_ROOT to a separate folder)"
    if (r / ".git").exists():
        return f"{r} is a git checkout"
    return None


# ── 경로 ────────────────────────────────────────────────────────────────
def _parts(rel: str) -> list[str]:
    parts = [p for p in str(rel).replace("\\", "/").split("/") if p]
    if not parts or not all(safepath.plain_name(p) for p in parts):
        raise SeedError(f"bad seed path: {rel!r}")
    return parts


def _rel(base: Path, rel: str) -> Path:
    """씨앗 쪽 경로 — 조각마다 한 이름이고 씨앗 밖으로 나가지 않아야 한다(링크로 나가도 거절)."""
    p = Path(base).joinpath(*_parts(rel))
    if not safepath.inside(base, p):
        raise SeedError(f"seed path escapes its folder: {rel!r}")
    return p


def _is_link(p: Path) -> bool:
    """심볼릭 링크 · 정션(재분석 지점)인가 — 따라가지 않고 그 이름 자체를 본다."""
    try:
        st = os.lstat(p)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _root_path(root: Path, rel: str, log: "_Log") -> Optional[Path]:
    """뿌리 쪽 경로 — 뿌리 안의 링크 · 정션 아래면 따라가지 않고 None(경고 한 줄). 뿌리 자체가 링크인 것은 괜찮다."""
    cur = Path(root)
    for part in _parts(rel):
        cur = cur / part
        if _is_link(cur):
            log.warn(f"{cur.relative_to(root).as_posix()} in the data folder is a link or junction; left it as is")
            return None
    return cur


# ── 씨앗 ────────────────────────────────────────────────────────────────
def load_manifest(seed_dir: Path) -> dict:
    try:
        doc = _read_json(Path(seed_dir) / MANIFEST)
    except (OSError, ValueError) as exc:
        raise SeedError(f"seed manifest unreadable: {exc}") from exc
    files = doc.get("files") if isinstance(doc, dict) else None
    if not isinstance(files, dict) or not files or not isinstance(doc.get("seed_version"), str) or not doc["seed_version"]:
        raise SeedError("seed manifest has no files or seed_version")
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in files.items()):
        raise SeedError("seed manifest has a malformed file entry")
    return doc


def verify_seed(seed_dir: Path, manifest: dict) -> None:
    """뿌리에 쓰기 전에 씨앗을 확인한다 — 매니페스트의 파일이 다 있고 해시가 맞고 카탈로그가 읽히는가(프리셋을 싣던 옛 씨앗이면
    프리셋이 객체인가까지). 어긋나면 SeedError 이고 뿌리에는 아무것도 쓰지 않았다."""
    for rel, want in sorted(manifest["files"].items()):
        if rel.startswith(("registry/repository_bundles/", "registry/evals/")):
            raise SeedError("Eval and Bundle definitions are not supported in this seed format")
        p = _rel(seed_dir, rel)
        try:
            data = p.read_bytes()
        except OSError as exc:
            raise SeedError(f"seed file missing: {rel}") from exc
        if sha256_bytes(data) != want:
            raise SeedError(f"seed file does not match its manifest: {rel}")
        if rel.startswith("registry/skills/") and rel.endswith(".md"):
            from backend import skill_store

            visibility = skill_store.visibility_bytes(data, name=Path(rel).name)
            if visibility != "public":
                raise SeedError(f"seed skill cannot be installed ({visibility}): {rel}")
        if not rel.endswith(".json"):
            continue
        try:
            doc = json.loads(data.decode("utf-8"))
        except ValueError as exc:
            raise SeedError(f"seed file is not JSON: {rel}") from exc
        if rel == "registry/models.json" and not (
                isinstance(doc, list) and all(isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"] for r in doc)):
            raise SeedError("seed registry/models.json is not a list of models")
        if rel == "registry/harnesses.json" and not (isinstance(doc, dict) and isinstance(doc.get("harnesses"), list)):
            raise SeedError("seed registry/harnesses.json has no harness list")
        if rel.startswith("structures/presets/") and not isinstance(doc, dict):
            raise SeedError(f"seed preset is not an object: {rel}")


def _manifest_parts(m: Any) -> tuple[dict[str, str], dict[str, list[str]]]:
    """매니페스트 → (파일 해시, 내장 행 submodels). 모양이 틀린 칸은 비운다(손편집 · 깨진 표식이 기동을 영영 막지 않게)."""
    if not isinstance(m, dict):
        return {}, {}
    files = m.get("files")
    files = {k: v for k, v in files.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(files, dict) else {}
    subs = m.get("models_submodels")
    subs = {k: [s for s in v if isinstance(s, str)] for k, v in subs.items()
            if isinstance(k, str) and isinstance(v, list)} if isinstance(subs, dict) else {}
    return files, subs


def _marker_manifest(manifest: dict) -> dict:
    files, subs = _manifest_parts(manifest)
    return {"files": files, "models_submodels": subs}


class _Shipped:
    """앞 판들이 출하했던 것 — 표식의 매니페스트와, 끝나지 못한 병합이 표식에 남긴 `pending` 매니페스트를 합친다. 표식이 없으면
    비어 있다(그 뿌리의 다른 내용은 모두 사용자 것으로 본다)."""

    def __init__(self, marker: Optional[dict]):
        marker = marker or {}
        pending = marker.get("pending") if isinstance(marker.get("pending"), dict) else {}
        self.hashes: dict[str, set[str]] = {}
        self.subs: dict[str, set[str]] = {}
        for m in (marker.get("manifest"), pending.get("manifest")):
            files, subs = _manifest_parts(m)
            for rel, h in files.items():
                self.hashes.setdefault(rel, set()).add(h)
            for mid, names in subs.items():
                self.subs.setdefault(mid, set()).update(names)


class _Log:
    """로그 폴더(`hostpath.log_folder`)의 `bootstrap.log` 에 덧붙일 줄 — `warn` 은 결과의 경고로도 돌려준다. 같은 줄은 한 번만."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.lines: list[str] = []
        self.warnings: list[str] = []

    def note(self, text: str) -> None:
        if text not in self.lines:
            self.lines.append(text)

    def warn(self, text: str) -> None:
        if text not in self.warnings:
            self.warnings.append(text)
            self.note(text)

    def flush(self) -> None:
        if not self.lines:
            return
        p = hostpath.log_folder(self.root) / LOG
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8", newline="\n") as f:
                for line in self.lines:
                    f.write(f"{_now()} {line}\n")
        except OSError:
            pass                                        # 기록 실패가 기동을 막지 않는다
        self.lines = []


# ── 깔기 ────────────────────────────────────────────────────────────────
def fresh_settings() -> dict[str, Any]:
    """새 뿌리에만 까는 설정 - 설계 어시스턴트 공급자의 설정 절이 정한다(`SettingsSection.fresh`). 공급자가 없으면 빈 설정이다. 병합(옛 설치)은 설정을
    바꾸지 않는다. 씨앗이 설정을 싣게 되면 그 판이 이긴다. 이음매는 맨 위가 아니라 여기서 묻는다."""
    return {section.key: dict(section.fresh) for section in design_assistant.current().settings_sections() if section.fresh is not None}


def __getattr__(name: str) -> Any:
    """옛 이름 `FRESH_SETTINGS` - `fresh_settings()` 의 값이다. 공급자가 바뀔 수 있어(시험이 `register` 로 고른다) 상수로 두지 않는다."""
    if name == "FRESH_SETTINGS":
        return fresh_settings()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _seed_fresh(seed_dir: Path, root: Path, manifest: dict, log: _Log) -> None:
    for rel in sorted(manifest["files"]):
        dst = _root_path(root, rel, log)
        if dst is not None:
            atomic_io.write_bytes(dst, _rel(seed_dir, rel).read_bytes())      # 바이트 그대로 — 매니페스트 해시와 맞아야 한다
    for d in ("structures", "runs", "registry/roster"):
        (root / d).mkdir(parents=True, exist_ok=True)
    settings = _root_path(root, "registry/settings.json", log)
    if settings is not None and not settings.exists():
        atomic_io.write_json(settings, fresh_settings())


# ── 백업 ────────────────────────────────────────────────────────────────
def _backup_name(version: Any) -> str:
    s = str(version or "").strip()
    return s if _BACKUP_NAME.fullmatch(s) and safepath.plain_name(s) else "unknown"


def _linked_dirs(folder: str, names: list[str]) -> list[str]:
    """사본에서 뺄 것 — 폴더 링크 · 정션(따라가면 뿌리 밖을 복사한다). 파일 링크는 내용을 복사한다."""
    return [n for n in names if _is_link(Path(folder) / n) and (Path(folder) / n).is_dir()]


def _backup(root: Path, old_version: Any, log: _Log) -> Path:
    """병합이 바꿀 수 있는 것(`BACKUP_PATHS`)을 `backups/<옛 판>/` 에 뜬다 — 이미 있으면 그것을 지킨다(앞 시도가 죽었다)."""
    base = root / "backups"
    name = _backup_name(old_version)
    dest = base / name
    if dest.is_dir() and not _is_link(dest):
        log.note(f"kept backups/{name} from an earlier attempt at this update")
        return dest
    base.mkdir(parents=True, exist_ok=True)
    for stale in base.glob(".partial-*"):                 # 앞 시도가 뜨다가 죽은 반쪽 사본
        if stale.is_dir() and not _is_link(stale):
            atomic_io.rmtree(stale)
    partial = base / f".partial-{name}-{os.getpid()}"
    partial.mkdir()
    for rel in BACKUP_PATHS:
        src = _root_path(root, rel, log)
        if src is None or not src.exists():
            continue
        dst = partial.joinpath(*_parts(rel))
        if src.is_dir():
            shutil.copytree(src, dst, ignore=_linked_dirs)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    atomic_io.rename(partial, dest)
    olds = sorted((p for p in base.iterdir()
                   if p != dest and p.is_dir() and not _is_link(p) and _backup_name(p.name) == p.name),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in olds[KEEP_BACKUPS - 1:]:
        atomic_io.rmtree(stale)
    return dest


# ── 프리셋(옛 판이 깐 것을 걷는다) ──────────────────────────────────────
def _org_refs(struct: Any) -> set[str]:
    """구조 안의 중첩 블록(`kind: "org"`)이 가리키는 id."""
    out: set[str] = set()
    nodes = ((struct or {}).get("graph") or {}).get("nodes") if isinstance(struct, dict) else None
    for n in nodes or []:
        if isinstance(n, dict) and n.get("kind") == "org" and isinstance(n.get("org_ref"), str):
            out.add(n["org_ref"])
    return out


def _structure_id(doc: Any) -> Optional[str]:
    meta = doc.get("meta") if isinstance(doc, dict) else None
    sid = meta.get("id") if isinstance(meta, dict) else None
    return sid if isinstance(sid, str) and safepath.plain_name(sid) else None


def _merge_presets(seed_dir: Path, root: Path, manifest: dict, log: _Log) -> None:
    """뿌리의 `structures/presets/` 를 씨앗과 같게 한다. 지금의 씨앗은 프리셋을 싣지 않으므로 이것은 은퇴 규칙이다 — 옛 판이 깐
    프리셋을 모두 걷되(병합 전 사본은 `BACKUP_PATHS` 가 뜬다), 저장한 팀이 중첩(`kind: "org"`)으로 가리키는 것은 저장본으로 남긴다.
    옛 패턴 블록(`kind: "method"`)으로 가리키던 팀은 구할 수 없다 — 그 블록은 빌더가 없어 어디서도 전개되지 않는다."""
    seed_presets = {rel for rel in manifest["files"] if rel.startswith("structures/presets/")}
    seed_ids: set[str] = set()
    for rel in sorted(seed_presets):
        new = _rel(seed_dir, rel).read_bytes()
        seed_ids.add(_structure_id(json.loads(new.decode("utf-8"))) or Path(rel).stem)
        dst = _root_path(root, rel, log)
        if dst is not None and (not dst.is_file() or dst.read_bytes() != new):
            atomic_io.write_bytes(dst, new)
    pdir = _root_path(root, "structures/presets", log)
    if pdir is None or not pdir.is_dir():
        return
    removed: dict[str, Path] = {}
    for p in sorted(pdir.glob("*.json")):
        if f"structures/presets/{p.name}" in seed_presets or _is_link(p):
            continue
        try:
            sid = _structure_id(_read_json(p)) or p.stem
        except (OSError, ValueError):
            sid = p.stem
        if sid in seed_ids:
            atomic_io.unlink(p, missing_ok=True)            # 새 판이 같은 id 를 다른 파일 이름으로 싣는다 — 옛 이름만 걷는다
            continue
        removed[sid] = p
    if removed:
        _keep_nested_removed_presets(root, removed, log)
        for p in removed.values():
            atomic_io.unlink(p, missing_ok=True)


def _keep_nested_removed_presets(root: Path, removed: dict[str, Path], log: _Log) -> None:
    """빠진 프리셋을 저장한 팀이 중첩으로 가리키면 그 프리셋을 저장본으로 남긴다(그 사본이 가리키는 빠진 프리셋에도). 같은 이름의
    파일이 이미 있으면 덮지 않는다 — 옛 프리셋은 병합 전 사본에 있다."""
    sdir = root / "structures"
    saved: dict[str, Any] = {}
    for p in sorted(sdir.glob("*.json")) + sorted((sdir / "generated").glob("*.json")):
        try:
            doc = _read_json(p)
        except (OSError, ValueError):
            continue
        saved[_structure_id(doc) or p.stem] = doc
    queue = [(sid, owner) for owner, doc in saved.items() for sid in _org_refs(doc) if sid in removed]
    while queue:
        sid, owner = queue.pop()
        if sid in saved:
            continue                                    # 같은 id 의 저장본이 이미 가린다
        src = removed[sid]
        try:
            data = src.read_bytes()
            doc = json.loads(data.decode("utf-8"))
        except (OSError, ValueError):
            log.warn(f"removed preset {sid} could not be read; saved team {owner} nests it (the old file is in backups)")
            continue
        target = sdir / f"{sid}.json"
        if target.exists() or _is_link(target):
            log.warn(f"removed preset {sid} was not kept as a saved team: structures/{sid}.json already exists "
                     f"(saved team {owner} nests it; the old preset is in backups)")
            continue
        atomic_io.write_bytes(target, data)
        saved[sid] = doc
        log.warn(f"kept removed preset {sid} as a saved team because {owner} nests it")
        queue.extend((ref, sid) for ref in _org_refs(doc) if ref in removed)


# ── 모델 카탈로그 ────────────────────────────────────────────────────────
def _is_user(row: dict) -> bool:
    return row.get("source") == "user"


def _merged_submodels(seed_row: dict, root_row: dict, shipped_subs: Optional[set[str]]) -> list[str]:
    """정책 (a): 새 씨앗 목록 + 새로 고침이 더한 이름(뿌리 목록 − 앞 판들이 출하한 목록) − 새 씨앗의 retire_after."""
    seed_subs = [s for s in (seed_row.get("submodels") or []) if isinstance(s, str)]
    root_subs = [s for s in (root_row.get("submodels") or []) if isinstance(s, str)]
    baseline = shipped_subs if shipped_subs is not None else set(seed_subs)
    retiring = set((seed_row.get("retire_after") or {}).keys()) if isinstance(seed_row.get("retire_after"), dict) else set()
    added = [s for s in root_subs if s not in baseline and s not in seed_subs and s not in retiring]
    return seed_subs + added


def _merge_models(seed_dir: Path, root: Path, shipped: _Shipped, log: _Log) -> None:
    from backend.model_catalog import project_row
    from backend.storage import validate_model_entry

    seed_rows = _read_json(seed_dir / "registry" / "models.json")
    path = _root_path(root, "registry/models.json", log)
    if path is None:
        return
    root_rows: Any = []
    if path.is_file():
        try:
            root_rows = _read_json(path)
        except (OSError, ValueError):
            log.warn("registry/models.json was unreadable; replaced with this version's catalog (the old file is in backups)")
            root_rows = []
    if not isinstance(root_rows, list):
        log.warn("registry/models.json was not a list; replaced with this version's catalog (the old file is in backups)")
        root_rows = []
    out: list[dict] = []
    first: dict[str, int] = {}
    for r in root_rows:
        if not (isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"]):
            continue
        if r["id"] in first and not _is_user(r) and not _is_user(out[first[r["id"]]]):
            log.warn(f"model {r['id']}: dropped a duplicate built-in entry")
            continue
        first.setdefault(r["id"], len(out))
        out.append(r)
    for seed_row in seed_rows:
        mid = seed_row["id"]
        if mid not in first:
            first[mid] = len(out)
            out.append(seed_row)
            continue
        current = out[first[mid]]
        if _is_user(current):
            log.warn(f"model {mid}: your own entry has the same id as a built-in one; kept yours")
            continue
        row = dict(seed_row)
        # 씨앗 행에는 모델 목록이 없다 — 카탈로그(코드와 함께 출하)가 채운 목록과 견준다. 사용자가 새로 고침으로 고정한 목록만 행에 남는다
        projected = project_row(seed_row)
        subs = _merged_submodels(projected, current, shipped.subs.get(mid))
        if subs != list(projected.get("submodels") or []):
            candidate = {**seed_row, "submodels": subs}
            for key in ("submodel_ids", "submodel_labels"):          # 새로 고침이 더한 이름은 제 ID 와 지금 이름도 가지고 온다(D814)
                said = current.get(key) if isinstance(current.get(key), dict) else {}
                added = {name: said[name] for name in subs if name in said and name not in (projected.get("submodels") or [])}
                if added:
                    candidate[key] = {**(seed_row.get(key) or {}), **added}
            errs = [e for e in validate_model_entry(project_row(candidate), projected=True) if any(k in e for k in _SUBMODEL_ERRORS)]
            if errs:
                log.warn(f"model {mid}: refreshed model list not kept ({'; '.join(errs)})")
            else:
                row = candidate
        out[first[mid]] = row
    atomic_io.write_json(path, out)


# ── 하네스 카탈로그 ──────────────────────────────────────────────────────
def _merge_harnesses(seed_dir: Path, root: Path, log: _Log) -> None:
    seed_doc = _read_json(seed_dir / "registry" / "harnesses.json")
    path = _root_path(root, "registry/harnesses.json", log)
    if path is None:
        return
    root_doc: Any = {}
    if path.is_file():
        try:
            root_doc = _read_json(path)
        except (OSError, ValueError):
            log.warn("registry/harnesses.json was unreadable; replaced with this version's catalog (the old file is in backups)")
            root_doc = {}
    root_rows = {r.get("id"): r for r in (root_doc.get("harnesses") or []) if isinstance(r, dict)} \
        if isinstance(root_doc, dict) and isinstance(root_doc.get("harnesses"), list) else {}
    rows = []
    seen = set()
    for seed_row in seed_doc.get("harnesses") or []:
        row = dict(seed_row)
        old = root_rows.get(row.get("id")) or {}
        for field in CARRIED_HARNESS_FIELDS:
            if old.get(field):
                row[field] = old[field]
        rows.append(row)
        seen.add(row.get("id"))
    rows.extend(r for hid, r in root_rows.items() if hid not in seen)
    atomic_io.write_json(path, {**seed_doc, "harnesses": rows})


# ── 문서(스킬 · 영혼 · 루브릭 · 프롬프트 · 별칭 표) ──────────────────────────
def _merge_doc(seed_dir: Path, root: Path, rel: str, shipped: _Shipped, log: _Log) -> None:
    dst = _root_path(root, rel, log)
    if dst is None:
        return
    new = _rel(seed_dir, rel).read_bytes()
    new_hash = sha256_bytes(new)
    before = shipped.hashes.get(rel, set())
    if not dst.exists():
        if before:                                      # 앞 판이 출하했는데 없다 — 사용자가 지웠다. 되살리지 않는다
            if new_hash not in before:
                log.warn(f"{rel}: you deleted it, so this version's changed copy was not added back")
            return
        atomic_io.write_bytes(dst, new)                 # 이번 판이 처음 싣는 문서
        return
    if not dst.is_file():
        return
    cur_hash = sha256_bytes(dst.read_bytes())
    if cur_hash == new_hash:
        return
    if cur_hash in before:
        atomic_io.write_bytes(dst, new)                 # 손대지 않은 출하본 — 새 판으로
    elif before and new_hash not in before:
        log.warn(f"{rel}: kept your edited copy; this version ships a changed one")


def _merge_docs(seed_dir: Path, root: Path, manifest: dict, shipped: _Shipped, log: _Log) -> None:
    for rel in sorted(manifest["files"]):
        parts = rel.split("/")
        if rel in DOC_FILES or (len(parts) == 3 and parts[0] == "registry" and parts[1] in DOC_KINDS):
            _merge_doc(seed_dir, root, rel, shipped, log)


def _merge(seed_dir: Path, root: Path, manifest: dict, shipped: _Shipped, log: _Log) -> None:
    _merge_presets(seed_dir, root, manifest, log)
    if "registry/models.json" in manifest["files"]:
        _merge_models(seed_dir, root, shipped, log)
    if "registry/harnesses.json" in manifest["files"]:
        _merge_harnesses(seed_dir, root, log)
    _merge_docs(seed_dir, root, manifest, shipped, log)
    (root / "registry" / "roster").mkdir(parents=True, exist_ok=True)


def ensure_root(root: Path, seed_dir: Path, app_version: str) -> dict:
    """뿌리를 이 판의 씨앗에 맞춘다. 반환 `{"state": seeded|merged|current, "seed_version", "warnings"}`."""
    root, seed_dir = Path(root), Path(seed_dir)
    root.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(root / LOCK, timeout=120):
        marker = read_marker(root)
        if marker and version_key(marker["app_version"]) > version_key(app_version):
            raise RootNewerError(str(marker["app_version"]), app_version)
        if marker and version_key(marker["app_version"]) == version_key(app_version):
            return {"state": "current", "seed_version": marker.get("seed_version"), "warnings": []}
        manifest = load_manifest(seed_dir)
        verify_seed(seed_dir, manifest)                  # 깨진 씨앗은 뿌리에 아무것도 쓰기 전에 거절한다
        log = _Log(root)
        try:
            if marker is None and not (root / "registry").exists():
                log.note(f"filled this data folder from the {app_version} seed")
                _seed_fresh(seed_dir, root, manifest, log)
                state = "seeded"
            else:
                old_version = (marker or {}).get("app_version") or "unknown"
                log.note(f"updating this data folder from {old_version} to {app_version}")
                _backup(root, old_version, log)
                shipped = _Shipped(marker)
                if marker is not None:                   # 끝나지 못하면 다음 기동이 이 매니페스트도 출하했던 것으로 본다
                    atomic_io.write_json(root / MARKER, {**marker, "pending": {
                        "app_version": app_version, "seed_version": manifest["seed_version"],
                        "manifest": _marker_manifest(manifest)}})
                _merge(seed_dir, root, manifest, shipped, log)
                state = "merged"
            created = (marker or {}).get("created_at")
            atomic_io.write_json(root / MARKER, {
                "app_version": app_version, "seed_version": manifest["seed_version"],
                "created_at": created if isinstance(created, str) else _now(), "updated_at": _now(),
                "manifest": _marker_manifest(manifest),
            })
        except BaseException as exc:
            log.note(f"update to {app_version} failed: {type(exc).__name__}: {exc}")
            raise
        finally:
            log.flush()
        return {"state": state, "seed_version": manifest["seed_version"], "warnings": list(log.warnings)}
