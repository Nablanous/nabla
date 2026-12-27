"""문서는 지금만 말한다(D829) - `docs/` 의 자리, 분야 문서의 크기, 살아 있는 문서의 끊긴 링크.

지난 계획과 조사는 git 이 갖고 있다(`docs/README.md` 의 「옛 문서를 볼 때」). 걷은 자리가 다시 생기면 에이전트가 낡은 글을 지금의 글로 읽는다.
글의 내용이 코드와 맞는지는 재지 않는다. 그것은 코드를 바꾼 PR 의 몫이다.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

import pytest

from _paths import REPO_ROOT as ROOT

FOLDERS = {
    "assets": "README 와 설명서의 그림",
    "brand": "∇ 로고를 잰 원본",
    "contracts": "코드 두 곳이 함께 지키는 약속",
    "decisions": "결정 기록",
    "domains": "지금의 모습",
    "guide": "쓰는 사람의 설명서",
    "labs": "Labs",
    "ops": "공개판 저장소",
    "plans": "짓는 동안의 계획 - 짓기를 마친 PR 이 지운다",
    "research": "조사와 우리 방법",
}
FILES = {"PORTABLE_FORMAT.md", "PRD.md", "README.md", "decisions.md", "design-standard.md", "roadmap.md"}
DOMAIN_BYTES = 45 * 1024

# 링크를 보지 않는 자리 - 그날의 기록이거나, 이 저장소가 쓰지 않은 글이거나, 다른 저장소로 갈 글이다
SKIPPED = ("docs/decisions/", "runtime/", "mobile/app/", "agents/", "registry/", "backend/", "tests/", "changelog.d/", "THIRD_PARTY", "CHANGELOG",
           "docs/ops/nabla-pro-", "scripts/oss_overlay/", "scripts/pro_overlay/", "frontend/src/assets/")
_CODE = re.compile(r"^(`{3,}|~{3,}).*?^\1[^\n]*$|`[^`\n]*`", re.M | re.S)
_LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)|(?:href|src)=\"([^\"]+)\"")
_OUTSIDE = re.compile(r"[a-z][a-z0-9+.-]*:|//|#", re.I)


def tracked(*patterns: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", "--", *patterns], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    return [name for name in out.split("\0") if name and (ROOT / name).exists()]


def dead_links(path: str, text: str, exists) -> list[str]:
    """이 문서가 가리키는데 없는 파일. 코드 안의 글과 밖의 주소는 링크가 아니다."""
    dead = []
    for found in _LINK.finditer(_CODE.sub("", text)):
        target = found.group(1) or found.group(2)
        if _OUTSIDE.match(target):
            continue
        spot = unquote(target.split("#", 1)[0].split("?", 1)[0])
        full = PurePosixPath(spot.lstrip("/")) if spot.startswith("/") else PurePosixPath(path).parent / spot
        if not exists(full):
            dead.append(target)
    return dead


def test_docs_holds_only_the_places_it_names():
    extra = set()
    for name in tracked("docs"):
        parts = PurePosixPath(name).parts
        if (parts[1] not in FOLDERS) if len(parts) > 2 else (parts[1] not in FILES):
            extra.add("/".join(parts[:2]))
    assert not extra, (f"docs/ 에 정하지 않은 자리가 생겼다: {sorted(extra)}. 지금 맞는 글이면 이미 있는 자리에 두고, 짓는 동안의 계획이면 docs/plans/ 에 둔다. "
                       "지난 일의 기록은 커밋과 PR 이 갖는다(D829)")


@pytest.mark.parametrize("path", sorted((ROOT / "docs" / "domains").glob("*.md")), ids=lambda path: path.name)
def test_a_domain_document_stays_short_enough_to_read(path: Path):
    size = len(path.read_bytes())
    assert size <= DOMAIN_BYTES, f"{path.name} 이 {size:,} 바이트다(상한 {DOMAIN_BYTES:,}). 지난 이야기와 까닭을 덜어 낸다. 까닭은 결정 번호로 가리킨다"


def test_no_living_document_points_at_a_missing_file():
    dead = {}
    for name in tracked("*.md"):
        if not name.startswith(SKIPPED):
            found = dead_links(name, (ROOT / name).read_text(encoding="utf-8"), lambda spot: (ROOT / spot).exists())
            if found:
                dead[name] = found
    assert not dead, "없는 파일을 가리키는 문서가 있다:\n" + "\n".join(f"  {name}: {', '.join(found)}" for name, found in sorted(dead.items()))


def test_the_link_check_reads_what_a_reader_can_press():
    text = ('[a](here.md) [b](gone.md#part) ![c](<../pic one.png>) [d](https://x.dev/gone.md) [e](#part) [f](/top.md "title") <img src="lost.png"> <a href="mailto:a@b.c">m</a>\n'
            "`[g](in-code.md)`\n```md\n[h](in-block.md)\n```\n")
    there = {PurePosixPath("docs/here.md"), PurePosixPath("docs/../pic one.png"), PurePosixPath("top.md")}
    assert dead_links("docs/page.md", text, there.__contains__) == ["gone.md#part", "lost.png"]
