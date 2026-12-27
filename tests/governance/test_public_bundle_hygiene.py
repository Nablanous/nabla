"""공개 앱의 구운 번들에 개인 식별자가 없는지 출하 위생 목록 한 벌로 검사한다.

파일 내용과 이름을 UTF-8 바이트로 보고 ASCII 대소문자를 무시한다. JS 번들이 비ASCII
글자를 \\uXXXX로 적는 경우도 잡는다. 가짜 번들에 심은 식별자가 반드시 실패해야 하며,
CI의 Build frontend 뒤에는 NABLA_REQUIRE_FRONTEND_TOOLS로 없는 번들도 실패시킨다.
추적 파일의 목록은 아무의 이름도 담지 않으므로(관리자의 식별자는 NABLA_RELEASE_FORBIDDEN_STRINGS 로 더한다) 거절 대조는 지어낸 식별자로 한다.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from _paths import REPO_ROOT
from scripts import internal_skills

HYGIENE = internal_skills.hygiene_rules(REPO_ROOT)
FORBIDDEN = HYGIENE["forbidden_strings"]
# 지어낸 식별자 — 계정 이름 · 홈 경로 · 공백 든 이름 · 한글 실명 꼴
SAMPLES = ["jdoe-sample", "/home/jdoe-sample", "jay doe sample", "홍길동"]
PUBLIC_BUNDLE = REPO_ROOT / "frontend" / "dist"
_ASCII_LOWER = bytes.maketrans(bytes(range(65, 91)), bytes(range(97, 123)))


def _escape(text: str, *, upper: bool) -> str:
    """비ASCII 글자를 JS 문자열의 \\uXXXX 철자로 바꾼다."""
    return "".join(c if ord(c) < 128 else (f"\\u{ord(c):04X}" if upper else f"\\u{ord(c):04x}") for c in text)


def spellings(needle: str) -> list[bytes]:
    out = [needle.encode("utf-8")]
    if not needle.isascii():
        out += [_escape(needle, upper=upper).encode("ascii") for upper in (False, True)]
    return [s.translate(_ASCII_LOWER) for s in out]


def files_of(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file()) if folder.is_dir() else []


def scan(folder: Path, needles: list[str]) -> dict[str, list[str]]:
    """파일별로 찾은 금지어만 돌려주며 파일 내용은 보고하지 않는다."""
    found = {}
    for path in files_of(folder):
        rel = path.relative_to(folder).as_posix()
        hay = (rel.encode("utf-8") + b"\0" + path.read_bytes()).translate(_ASCII_LOWER)
        hits = [needle for needle in needles if any(s in hay for s in spellings(needle))]
        if hits:
            found[rel] = hits
    return found


def check_public(folder: Path, needles: list[str] = FORBIDDEN) -> list[str]:
    if not files_of(folder):
        return [f"{folder}: no files to check (the bundle is missing or empty)"]
    return [f"{folder}/{rel}: forbidden string {ascii(hit)}"
            for rel, hits in scan(folder, needles).items() for hit in hits]


def _need_bundles(*folders: Path) -> None:
    missing = [str(folder) for folder in folders if not files_of(folder)]
    if missing:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop(f"built bundles are missing: {missing} (run the frontend build first)")


def _bundle(folder: Path, **files: str) -> Path:
    for name, text in files.items():
        path = folder / "assets" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    return folder


def test_a_clean_public_bundle_passes(tmp_path):
    assert any(not needle.isascii() for needle in SAMPLES)
    assert check_public(_bundle(tmp_path, **{"app.js": "console.log('hello')"}), SAMPLES) == []


@pytest.mark.parametrize("needle", SAMPLES)
@pytest.mark.parametrize("case", ["original", "upper", "lower"])
def test_a_planted_identifier_fails_in_any_case(tmp_path, needle, case):
    variant = needle if case == "original" else getattr(needle, case)()
    folder = _bundle(tmp_path, **{"bad.js": f"x='{variant}'", "clean.js": "console.log('hello')"})
    problems = "\n".join(check_public(folder, SAMPLES))
    assert "bad.js" in problems and "clean.js" not in problems and ascii(needle) in problems
    assert "x=" not in problems


@pytest.mark.parametrize("upper", [False, True])
def test_a_non_ascii_identifier_is_caught_in_its_unicode_escape_spelling(tmp_path, upper):
    needle = next(s for s in SAMPLES if not s.isascii())
    folder = _bundle(tmp_path, **{"app.js": f'var s="{_escape(needle, upper=upper)}"'})
    assert ascii(needle) in "\n".join(check_public(folder, SAMPLES))


@pytest.mark.parametrize("needle", SAMPLES)
def test_file_names_are_scanned_too(tmp_path, needle):
    folder = _bundle(tmp_path, **{needle.lstrip("/") + "-chunk.js": "console.log('hello')"})
    assert ascii(needle) in "\n".join(check_public(folder, SAMPLES))


def test_a_missing_or_empty_bundle_never_passes(tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("NABLA_REQUIRE_FRONTEND_TOOLS", "1")
    for folder in (empty, tmp_path / "missing"):
        assert check_public(folder)
        with pytest.raises(pytest.fail.Exception, match="built bundles are missing"):
            _need_bundles(folder)


def test_a_built_public_bundle_carries_no_forbidden_string():
    _need_bundles(PUBLIC_BUNDLE)
    assert check_public(PUBLIC_BUNDLE) == []


def test_a_built_public_bundle_passes_the_check_the_installer_makes():
    """설치 파일을 구울 때의 검사(재명명 D224 · 지킨 글꼴 D666)를 여기서 먼저 한다. 화면 코드에 상류의 이름이 한 번이라도 남으면 출시가 거기서 멈춘다."""
    _need_bundles(PUBLIC_BUNDLE)
    node = shutil.which("node")
    # 검사가 쓰는 파서(oxc-parser)는 포크의 scripts 꾸러미에 있다 - 화면 묶음만 구울 때 까는 꾸러미에는 없다
    if node is None or not (REPO_ROOT / "runtime" / "scripts" / "node_modules" / "oxc-parser").is_dir():
        (pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip)(
            "node and the engine's scripts packages are needed (pnpm -C runtime install --filter @nabla-engine/scripts)")
    done = subprocess.run([node, str(REPO_ROOT / "desktop" / "scripts" / "check-bundle.mjs"), str(REPO_ROOT / "frontend"),
                           str(REPO_ROOT / "runtime"), str(PUBLIC_BUNDLE)],
                          cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    assert done.returncode == 0, done.stderr[-3000:]
