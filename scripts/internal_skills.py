"""공개물과 캡처가 같은 Skill 판정을 쓰게 하는 입구. 실제 사용자 데이터의 정리는 하지 않는다."""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if sys.path[:1] != [str(REPO)]:
    sys.path.insert(0, str(REPO))

from backend import skill_store  # noqa: E402


def ascii_lower(data: bytes) -> bytes:
    """ASCII 글자만 소문자로 — latin-1 로 풀어 낮추면 한글 바이트가 바뀌어 한글 실명이 영영 안 걸린다(S14 검토)."""
    return bytes(b + 32 if 65 <= b <= 90 else b for b in data)


def hygiene_hits(data: bytes, needles: list[str]) -> list[str]:
    hay = ascii_lower(data)
    return [n for n in needles if ascii_lower(n.encode("utf-8")) in hay]


# 개인 식별자(계정 이름 · 실명 · tailnet 이름)는 추적 파일에 적지 않는다 — 공개될 목록에 이름을 적으면 그것이 곧 새는 것이다. 관리자가 이 환경변수
# (쉼표 구분)로 넣고, 위생 목록을 읽는 자리(씨앗 · 릴리스 노트 · 설치본 · 시험)가 모두 파일의 목록에 합친다. 데스크톱 빌드의 `hygieneRules` 와 같은 규칙이다.
FORBIDDEN_STRINGS_ENV = "NABLA_RELEASE_FORBIDDEN_STRINGS"


def extra_forbidden_strings(environ=None) -> list[str]:
    """`NABLA_RELEASE_FORBIDDEN_STRINGS` 의 항목 — 앞뒤 공백을 걷고 빈 항목은 버린다(안의 공백은 둔다: `jay doe` 같은 이름)."""
    raw = (os.environ if environ is None else environ).get(FORBIDDEN_STRINGS_ENV, "")
    return [item.strip() for item in raw.split(",") if item.strip()]


def hygiene_rules(root: Path = REPO) -> dict:
    rules = json.loads((Path(root) / "desktop" / "release-hygiene.json").read_text(encoding="utf-8"))
    rules["forbidden_strings"] = list(dict.fromkeys([*rules["forbidden_strings"], *extra_forbidden_strings()]))
    return rules


def _linked(path: Path) -> bool:
    st = path.lstat()
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def private_skill_files(registry_dir: Path) -> list[Path]:
    """internal과 판독 불가 파일을 모은다. 링크는 읽지 않고 판독 불가로 취급한다."""
    directory = Path(registry_dir) / "skills"
    if not directory.exists():
        return []
    if _linked(directory):
        raise ValueError("A skill directory cannot be a link or junction")
    out = []
    for path in sorted(directory.glob("*.md")):
        try:
            if _linked(path):
                visibility = "unknown"
            else:
                with path.open("rb") as stream:
                    visibility = skill_store.visibility_bytes(stream.read(skill_store.MAX_FILE_BYTES + 1), name=path.name)
        except OSError:
            visibility = "unknown"
        if visibility != "public":
            out.append(path)
    return out


def private_skill_names(registry_dir: Path) -> list[str]:
    return sorted({name for path in private_skill_files(registry_dir) for name in (path.name, path.stem)})


def name_mentions(text: str, names: list[str]) -> list[str]:
    """파일 식별자를 단어 경계로 찾는다. 짧은 이름이 다른 단어의 일부인 경우는 제외한다."""
    import re

    return [name for name in names if re.search(r"(?<![a-z0-9_])" + re.escape(name) + r"(?![a-z0-9_])", text, re.I)]


def sanitize_capture(root: Path) -> list[str]:
    """검증된 캡처 사본에서만 비공개 파일과 표시용 참조를 뺀다. 제품의 부착·내보내기는 이 문을 쓰지 않는다."""
    from backend import atomic_io, bootstrap, eval_store, repository_bundle_store as bundles, safepath

    root = Path(os.path.abspath(root))
    if root.resolve() != root or any(_linked(parent) for parent in (root, *root.parents)):
        raise ValueError("A capture root cannot contain links or junctions")
    if any((root / name).exists() for name in (".git", "backend", bootstrap.MARKER)):
        raise ValueError("Refusing to sanitize a checkout or an installed data folder")
    if not (root / "registry" / "roster").is_dir():
        raise ValueError("The capture root must be an isolated registry copy")
    files = private_skill_files(root / "registry")
    eval_files = []
    for path in (root / "registry" / "evals").glob("*.json"):
        try:
            if _linked(path):
                raise ValueError("Linked eval")
            with path.open("rb") as stream:
                doc = eval_store.validate(eval_store.decode(stream.read(eval_store.MAX_BYTES + 1)), check_path=False)
            if doc.get("visibility", "public") != "public":
                eval_files.append(path)
        except (OSError, ValueError):
            eval_files.append(path)
    private_packages = []
    package_root = root / "registry" / "repository_bundles"
    if package_root.exists():
        if _linked(package_root):
            raise ValueError("A capture Bundle folder cannot contain links")
        for directory in package_root.iterdir():
            if not directory.is_dir():
                continue
            try:
                if _linked(directory) or bundles.visibility_of(bundles._read_payload(directory)) != "public":
                    private_packages.append(directory)
            except (OSError, ValueError):
                private_packages.append(directory)
    removed_evals = {path.stem for path in eval_files}
    removed_packages = {path.name for path in private_packages}
    package_folders = [*private_packages, *(root / "config" / "repository_bundles" / name for name in removed_packages)]
    targets = []
    # 하위 링크를 따라가기 전에 각 조각을 검사한다. 캡처 사본 안의 설치 사본도 함께 제외한다.
    for folder in package_folders:
        if not folder.exists():
            continue
        stack = [folder]
        while stack:
            path = stack.pop()
            if _linked(path) or not safepath.inside(root, path):
                raise ValueError("A capture package cannot contain links")
            targets.append(path)
            if path.is_dir():
                stack.extend(path.iterdir())
    excluded = {skill_store.reference_key(path.name) for path in files}
    # 먼저 모든 대상의 경계를 검사한다. 링크 아래 문서를 일부 고친 뒤 실패하는 일을 피한다.
    documents = [*(root / "registry" / "roster").glob("*.json"), *(root / "structures").glob("*.json"),
                 *(root / "structures" / "generated").glob("*.json")]
    for path in [*files, *eval_files, *targets, *documents]:
        if _linked(path) or not safepath.inside(root, path):
            raise ValueError("A capture document cannot escape its isolated root")
        parent = path.parent
        while parent != root:
            if _linked(parent):
                raise ValueError("A capture document cannot be below a link or junction")
            parent = parent.parent
    updates = []
    for path in documents:
        doc = json.loads(path.read_bytes().decode("utf-8"))
        if not isinstance(doc, dict):
            raise ValueError("A capture document must be an object")
        changed = False
        holders = [doc.get("harness")] if path.parent.name == "roster" else [doc, *((doc.get("graph") or {}).get("nodes", []))]
        for holder in holders:
            if not isinstance(holder, dict):
                continue
            for key in ("skills", "agent_skills"):
                value = holder.get(key)
                if isinstance(value, list):
                    kept = [name for name in value if not isinstance(name, str) or skill_store.reference_key(name) not in excluded]
                    if kept != value:
                        holder[key] = kept
                        changed = True
            for key, excluded_ids in (("evals", removed_evals), ("agent_evals", removed_evals),
                                      ("repository_bundles", removed_packages), ("agent_repository_bundles", removed_packages),
                                      ("squad_repository_bundles", removed_packages), ("team_repository_bundles", removed_packages)):
                value = holder.get(key)
                if isinstance(value, list):
                    kept = [name for name in value if name not in excluded_ids]
                    if kept != value:
                        holder[key] = kept
                        changed = True
        if changed:
            updates.append((path, doc))
    for path, doc in updates:
        atomic_io.write_json(path, doc)
    for path in [*files, *eval_files]:
        atomic_io.unlink(path)
    for folder in package_folders:
        if folder.exists():
            atomic_io.rmtree(folder)
    return [path.name for path in [*files, *eval_files, *private_packages]]


def main() -> None:
    parser = argparse.ArgumentParser(description="Read private skill names or sanitize an isolated capture copy")
    choices = parser.add_mutually_exclusive_group(required=True)
    choices.add_argument("--registry", type=Path)
    choices.add_argument("--sanitize-root", type=Path)
    args = parser.parse_args()
    result = sanitize_capture(args.sanitize_root) if args.sanitize_root else private_skill_names(args.registry)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
