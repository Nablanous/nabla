"""판 올림 — 판을 말하는 여덟 자리를 같은 값으로 바꾼다(S18, D145 의 "판은 한 곳").

정본은 `pyproject.toml` 의 `[project] version` 이다. 나머지가 그것을 따라 한다: 프런트 · 셸의 `package.json` 과 잠금 파일 두 칸
(최상위 `version` · `packages[""].version`), `uv.lock` 의 `nabla` 항목, README 배지(alt 와 shields 주소), CHANGELOG(맨 위
`## [Unreleased]` 의 기존 항목 뒤에 `changelog.d/*.md` 조각을 이름순으로 모아 `## [X.Y.Z] — YYYY-MM-DD` 로 닫고
그 위에 빈 `## [Unreleased]` 를 다시 열고, 파일 끝 링크 정의에 한 줄). 쓴 조각은 모든 파일을 쓴 뒤 지운다.

    python scripts/bump_version.py 0.3.0 [--date 2026-10-02] [--root <레포>]

판은 지금보다 높아야 한다 — 나쁜 릴리스는 더 높은 판으로만 고친다(마스터 플랜 §12). 지금 자리들이 서로 다르면 올리지 않는다(먼저
맞춘다). 모든 파일과 조각을 검증하고 원본을 보관한 뒤 파일별로 교체한다. 실패하면 역순으로 복구한다. 줄 끝은 LF 다.
`docs/PRD.md` 의 범위 판은 PRD 를 다시 쓰는 사람이 바꾼다 — 이 스크립트 밖이다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
PACKAGES = ("frontend", "desktop")


class BumpError(RuntimeError):
    pass


def parse(version: str) -> tuple[int, int, int]:
    m = SEMVER.match(version or "")
    if not m:
        raise BumpError(f"not a version like 1.2.3: {version!r}")
    return tuple(int(x) for x in m.groups())


def _one(pattern: str, text: str, where: str, flags: int = 0) -> re.Match:
    found = list(re.finditer(pattern, text, flags))
    if len(found) != 1:
        raise BumpError(f"{where}: expected exactly one match for {pattern!r}, found {len(found)}")
    return found[0]


def _replace(text: str, m: re.Match, group: int, value: str) -> str:
    return text[: m.start(group)] + value + text[m.end(group):]


def pyproject(text: str) -> tuple[str, str]:
    """`[project]` 절의 version 줄 — 판과 그 줄의 자리."""
    m = _one(r'^\[project\]\n(?:(?!^\[).*\n)*?version = "([^"]*)"$', text, "pyproject.toml", re.M)
    return m.group(1), m


def bump_pyproject(text: str, new: str) -> str:
    _old, m = pyproject(text)
    return _replace(text, m, 1, new)


def _json_dump(obj: dict) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def _load_json_keeping_format(text: str, where: str) -> dict:
    """npm 이 쓴 모양(들여쓰기 2 · 끝 줄바꿈)과 같게 다시 쓸 수 있을 때만 받는다 — 판 한 줄 말고 다른 줄이 바뀌지 않게."""
    obj = json.loads(text)
    if _json_dump(obj) != text.replace("\r\n", "\n"):
        raise BumpError(f"{where}: rewriting it would change more than the version (not npm's 2-space JSON)")
    return obj


def bump_package(text: str, new: str, where: str) -> tuple[str, str]:
    obj = _load_json_keeping_format(text, where)
    old = obj.get("version")
    obj["version"] = new
    return _json_dump(obj), old


def bump_lock(text: str, new: str, where: str) -> tuple[str, list[str]]:
    obj = _load_json_keeping_format(text, where)
    root_pkg = (obj.get("packages") or {}).get("")
    if not isinstance(root_pkg, dict):
        raise BumpError(f'{where}: no packages[""] entry')
    olds = [obj.get("version"), root_pkg.get("version")]
    obj["version"] = new
    root_pkg["version"] = new
    return _json_dump(obj), olds


def uv_lock(text: str) -> tuple[str, re.Match]:
    m = _one(r'^\[\[package\]\]\nname = "nabla"\nversion = "([^"]*)"$', text, "uv.lock", re.M)
    return m.group(1), m


def bump_readme(text: str, old: str, new: str) -> str:
    alt = _one(rf'alt="Version ({re.escape(old)})"', text, "README.md")
    text = _replace(text, alt, 1, new)
    badge = _one(rf"badge/version-({re.escape(old)})-", text, "README.md")
    return _replace(text, badge, 1, new)


LINK = re.compile(r"^\[(\d+\.\d+\.\d+)\]: (\S+)/releases/tag/v\1$", re.M)


def _read(path: Path, originals: dict[Path, bytes], encoding: str = "utf-8") -> str:
    if path not in originals:
        if path.is_symlink() or not path.is_file():
            raise BumpError(f"{path}: expected a regular file")
        originals[path] = path.read_bytes()
    return originals[path].decode(encoding).replace("\r\n", "\n").replace("\r", "\n")


def read_fragments(root: Path, originals: dict[Path, bytes] | None = None) -> dict[Path, str]:
    """README 를 뺀 직접 자식 .md 를 이름순으로 읽고 불릿 형식을 검증한다. 쓰지 않는다."""
    fragments = {}
    if originals is None:
        originals = {}
    for path in sorted((root / "changelog.d").glob("*.md")):
        if path.name == "README.md":
            continue
        where = path.relative_to(root).as_posix()
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*\.md", path.name):
            raise BumpError(f"{where}: use a lowercase kebab-case .md filename")
        try:
            body = _read(path, originals, "utf-8-sig")
        except (OSError, UnicodeError) as err:
            raise BumpError(f"{where}: cannot read a UTF-8 changelog fragment ({type(err).__name__})") from err
        has_bullet = False
        for number, line in enumerate(body.splitlines(), 1):
            if not line.strip():
                continue
            if re.match(r"^- \S", line) and not re.match(r"#{1,6}(?:\s|$)", line[2:]):
                has_bullet = True
            elif (has_bullet and line.startswith("  ") and not re.match(r"#{1,6}(?:\s|$)", line.lstrip())
                  and not re.fullmatch(r"[=-]+", line.strip())):
                continue
            else:
                raise BumpError(f"{where}:{number}: expected a '- ' bullet or an indented continuation; headings are not allowed")
        if not has_bullet:
            raise BumpError(f"{where}: expected at least one '- ' bullet; empty fragments are not allowed")
        fragments[path] = body.strip("\n\r")
    return fragments


def bump_changelog(text: str, new: str, date: str, fragments: str = "") -> str:
    first = re.search(r"^## .*$", text, re.M)
    if not first or first.group(0) != "## [Unreleased]":
        raise BumpError("CHANGELOG.md: the first section must be ## [Unreleased]")
    if re.search(rf"^## \[{re.escape(new)}\]", text, re.M):
        raise BumpError(f"CHANGELOG.md already has a [{new}] section")
    if fragments:
        following = re.search(r"^## |^\[\d+\.\d+\.\d+\]:", text[first.end():], re.M)
        end = first.end() + following.start() if following else len(text)
        # 옛 마지막 소제목(예: Fixed)의 뜻이 새 조각까지 덮지 않게 중립 절을 연다.
        text = text[:end].rstrip() + "\n\n### Changes\n\n" + fragments + "\n\n" + text[end:]
    text = text[: first.start()] + f"## [Unreleased]\n\n## [{new}] — {date}" + text[first.end():]
    link = LINK.search(text)
    if not link:
        raise BumpError("CHANGELOG.md: no link definition like [X.Y.Z]: <repo>/releases/tag/vX.Y.Z to copy")
    line = f"[{new}]: {link.group(2)}/releases/tag/v{new}\n"
    return text[: link.start()] + line + text[link.start():]


def plan(root: Path, new: str, date: str, *, originals: dict[Path, bytes] | None = None) -> dict[Path, str | None]:
    """바꿀 파일 → 새 내용(None 은 소비한 조각 삭제). 아무것도 쓰지 않는다."""
    parse(new)
    if originals is None:
        originals = {}
    read = lambda rel: _read(root / rel, originals)  # noqa: E731
    out: dict[Path, str | None] = {}
    current, _ = pyproject(read("pyproject.toml"))
    seen = {"pyproject.toml": current}
    for folder in PACKAGES:
        text, old = bump_package(read(f"{folder}/package.json"), new, f"{folder}/package.json")
        out[root / folder / "package.json"] = text
        seen[f"{folder}/package.json"] = old
        text, olds = bump_lock(read(f"{folder}/package-lock.json"), new, f"{folder}/package-lock.json")
        out[root / folder / "package-lock.json"] = text
        seen[f"{folder}/package-lock.json"] = olds[0]
        seen[f'{folder}/package-lock.json packages[""]'] = olds[1]
    lock_old, lock_m = uv_lock(read("uv.lock"))
    seen["uv.lock"] = lock_old
    wrong = {k: v for k, v in seen.items() if v != current}
    if wrong:
        raise BumpError(f"the version sites disagree with pyproject.toml ({current}): {wrong} — fix that first")
    if parse(new) <= parse(current):
        raise BumpError(f"{new} is not higher than the current {current}")
    out[root / "pyproject.toml"] = bump_pyproject(read("pyproject.toml"), new)
    out[root / "uv.lock"] = _replace(read("uv.lock"), lock_m, 1, new)
    out[root / "README.md"] = bump_readme(read("README.md"), current, new)
    fragments = read_fragments(root, originals)
    out[root / "CHANGELOG.md"] = bump_changelog(read("CHANGELOG.md"), new, date, "\n\n".join(fragments.values()))
    out.update({path: None for path in fragments})
    return out


def apply_changes(root: Path, changes: dict[Path, str | None], originals: dict[Path, bytes]) -> None:
    """같은 파일시스템에 새 파일과 복구본을 준비한다. 원본 바이트가 달라진 대상은 덮어쓰지 않는다."""
    work = Path(tempfile.mkdtemp(prefix=".bump-version-", dir=root))
    applied: list[Path] = []
    unrestored: list[Path] = []

    def verify(path: Path, expected: bytes) -> None:
        if path.is_symlink() or path.read_bytes() != expected:
            raise BumpError(f"{path}: file changed during version bump")

    try:
        for path, text in changes.items():
            rel = path.relative_to(root)
            backup = work / "original" / rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(originals[path])
            shutil.copymode(path, backup)
            verify(backup, originals[path])
            if text is not None:
                staged = work / "new" / rel
                staged.parent.mkdir(parents=True, exist_ok=True)
                staged.write_text(text, encoding="utf-8", newline="\n")
                shutil.copymode(path, staged)
                verify(staged, text.encode())
        for path, text in changes.items():
            if text is not None:
                verify(path, originals[path])
                os.replace(work / "new" / path.relative_to(root), path)
                applied.append(path)
        # 실제로 교체한 파일 전부를 다시 읽은 뒤에만 조각을 소비한다.
        for path, text in changes.items():
            if text is not None:
                verify(path, text.encode())
        for path, text in changes.items():
            if text is None:
                verify(path, originals[path])
                path.unlink()
                applied.append(path)
    except BaseException as err:
        for path in reversed(applied):
            try:
                text = changes[path]
                if text is not None:
                    verify(path, text.encode())
                elif path.exists() or path.is_symlink():
                    raise BumpError(f"{path}: fragment was recreated")
                os.replace(work / "original" / path.relative_to(root), path)
            except (OSError, BumpError):
                unrestored.append(path.relative_to(root))
        if unrestored:
            raise BumpError(f"{err}. Restore {', '.join(map(str, unrestored))} from {work / 'original'}") from err
        raise
    finally:
        if not unrestored:
            shutil.rmtree(work)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Raise the version everywhere it is written.")
    ap.add_argument("version", help="the new version, for example 0.3.0")
    ap.add_argument("--date", default=dt.date.today().isoformat(), help="release date for CHANGELOG.md (default: today)")
    ap.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    try:
        dt.date.fromisoformat(args.date)
        originals: dict[Path, bytes] = {}
        changes = plan(args.root, args.version, args.date, originals=originals)
        apply_changes(args.root, changes, originals)
    except (BumpError, ValueError, OSError) as err:
        print(f"bump_version: {err}", file=sys.stderr)
        return 1
    for path in changes:
        action = "removed " if changes[path] is None else ""
        print(f"  {action}{path.relative_to(args.root).as_posix()}")
    written = sum(text is not None for text in changes.values())
    print(f"version {args.version} written to {written} files - review CHANGELOG.md, then commit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
