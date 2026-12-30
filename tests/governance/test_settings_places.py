"""사람이 읽는 글이 가리키는 Settings 자리는 지금의 Settings 칸에 있는 절이다(플랫폼 N7, D670).

Settings 가 한 칸(18절)이 된 뒤에도 거절 문장 · 툴팁 · 공개 안내서에 옛 대화상자의 자리(`Settings › Connections` · `Settings › Connection keys` ·
`Settings › Design assistant` · `Settings › Members` …)가 남아 있었다. 이 시험은 화면 글(프런트엔드의 주석 밖 글, 백엔드의 문자열 상수 - 독스트링 · 주석 밖)과
공개 안내서(`docs/guide` · `README.md` · `.env.example`)에서 `Settings ›`(또는 `Settings >`) 바로 뒤의 이름이 `components/settings/sections.js` 의 절 제목인지 잰다.
옮겨 간 자리는 그 이름으로 적는다 - 연결 · 계정 · 설계 어시스턴트는 `Agent Hub › Providers`, 연결 열쇠 · 에이전트 신원 · 깨우기는 `Settings › Agent access`.
"""
from __future__ import annotations

import io
import re
import tokenize
from collections import Counter

import pytest

from _paths import REPO_ROOT
from _reviewed import assert_reviewed

SECTIONS = REPO_ROOT / "frontend" / "src" / "components" / "settings" / "sections.js"
# `Settings ›` 뒤의 첫 이름 - 절 제목은 대문자로 시작하는 낱말들이다(`Diffs & reviews` · `Projects & Git`)
PLACE = re.compile(r"Settings ?(?:›|>|&gt;|\\u203a) ?([A-Z][A-Za-z]*(?: (?:&|[a-zA-Z]+))*)")
# 다른 앱의 Settings(GitHub · Windows) - 안내서가 그 화면의 길을 적는다
OTHER_APPS = ("Developer settings", "Secrets and variables", "Personal access tokens", "Apps")
DOCS = ("docs/guide/*.md", "README.md", ".env.example")
# 옛 절 이름을 남겨 둔 자리와 그 수 - 보호 토큰이 든 줄이라 글자만 고쳐도 하드스톱 승인이 든다(backend/hard_stops.py)
KEPT: Counter[tuple[str, str]] = Counter()


REVIEWED_TITLES = [
    "API keys",
    "About",
    "Account",
    "Agent access",
    "Appearance",
    "Approvals",
    "Browser",
    "Chat",
    "Computer use",
    "Computers",
    "Connect Apps",
    "Diffs & reviews",
    "Maintenance",
    "Memory",
    "New threads",
    "Notifications",
    "Power",
    "Privacy",
    "Projects & Git",
    "Scheduled prompts",
    "Shortcuts",
    "Spend",
    "Voice",
]


def _titles() -> set[str]:
    titles = set(re.findall(r"title: '([^']+)'", SECTIONS.read_text(encoding="utf-8")))
    assert_reviewed(titles, REVIEWED_TITLES, "REVIEWED_TITLES in test_settings_places.py")
    return titles


def _known(name: str, titles: set[str]) -> bool:
    """이름이 절 제목으로 시작하는가 - 글 속에서는 제목 뒤에 낱말이 이어 붙는다(`Settings › API keys to refresh`)."""
    return any(name == t or name.startswith(t + " ") for t in titles) or any(name.startswith(o) for o in OTHER_APPS)


def _js_strings(text: str):
    """주석 줄 밖의 줄 - 줄 전체가 `//` · `*` · `/*` · `{/*` 로 시작하는 줄은 읽지 않는다."""
    for number, line in enumerate(text.splitlines(), 1):
        if not line.lstrip().startswith(("//", "*", "/*", "{/*")):
            yield number, line.split(" // ")[0]


def _py_strings(text: str):
    """문자열 상수(f-string 의 글 조각 포함) - 독스트링(세 따옴표)과 주석은 빼고."""
    kinds = {tokenize.STRING} | ({tokenize.FSTRING_MIDDLE} if hasattr(tokenize, "FSTRING_MIDDLE") else set())
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type in kinds and not tok.string.lstrip("rbfuRBFU").startswith(('"""', "'''")):
            yield tok.start[0], tok.string


def _sources():
    for path in sorted((REPO_ROOT / "frontend" / "src").rglob("*.js*")):
        if path.suffix in (".js", ".jsx"):
            yield path, _js_strings(path.read_text(encoding="utf-8"))
    for path in sorted((REPO_ROOT / "backend").rglob("*.py")):
        yield path, _py_strings(path.read_text(encoding="utf-8"))
    for pattern in DOCS:
        for path in sorted(REPO_ROOT.glob(pattern)):
            yield path, enumerate(path.read_text(encoding="utf-8").splitlines(), 1)


def test_every_settings_place_in_copy_is_a_section_of_the_settings_pane():
    titles = _titles()
    seen, wrong, kept = 0, [], Counter()
    for path, lines in _sources():
        rel = path.relative_to(REPO_ROOT).as_posix()
        for number, line in lines:
            for name in PLACE.findall(line):
                seen += 1
                if _known(name, titles):
                    continue
                if (rel, name) in KEPT:
                    kept[rel, name] += 1
                else:
                    wrong.append(f"{rel}:{number}: Settings › {name}")
    assert seen >= 40, f"Settings 자리를 {seen}개만 찾았다 - 스캐너가 글을 못 읽고 있다"
    assert not wrong, ("지금의 Settings 칸에 없는 자리 - sections.js 의 절 제목으로 적는다(옮겨 간 것은 Agent Hub › Providers · "
                       "Settings › Agent access 따위):\n  " + "\n  ".join(wrong))
    assert kept == KEPT, f"남겨 둔 자리의 수가 KEPT 와 다르다(그 줄을 고쳤으면 KEPT 에서도 지운다): {dict(kept)}"


@pytest.mark.parametrize("line, found", [
    ("Add it in Settings › API keys to use Del in Chat.", ["API keys to use Del in Chat"]),   # 제목 뒤의 낱말은 _known 이 가른다
    ("Raise the cap in Settings > Spend, or ask again tomorrow.", ["Spend"]),
    ("(Settings › Connection keys)", ["Connection keys"]),
    ("see Settings › Agent access › Personal agent wake", ["Agent access"]),
    ("Open Settings from anywhere", []),
])
def test_the_place_scanner_reads_the_first_name_after_settings(line, found):
    assert PLACE.findall(line) == found


def test_old_places_are_refused_and_sections_with_a_tail_are_known():
    titles = _titles()
    assert not _known("Connection keys", titles) and not _known("Design assistant", titles) and not _known("Members", titles)
    assert _known("API keys to use Del in Chat", titles) and _known("Diffs & reviews", titles) and _known("Agent access", titles)


# 옛 Agents 탭으로 가는 단추 이름 - 탭은 Agent Hub 가 됐고 단추는 `Open Agent Hub` 다(AddBlockMenu · AttachmentTarget, 플랫폼 N7)
OLD_BUTTON = re.compile(r"Open Agents\b")


def test_no_copy_or_guide_names_the_old_open_agents_button():
    wrong = [f"{path.relative_to(REPO_ROOT).as_posix()}:{number}" for path, lines in _sources()
             for number, line in lines if OLD_BUTTON.search(line)]
    assert not wrong, "옛 Agents 탭의 단추 이름 - `Open Agent Hub` 로 적는다:\n  " + "\n  ".join(wrong)


# 자리 사이의 기호는 `›` 하나다(spend.js · CostApprovals.jsx 와 같은 글) - 스캐너는 `>` 도 읽지만 글은 그렇게 쓰지 않는다(플랫폼 N7 수정 2)
ASCII_PLACE = re.compile(r"Settings ?(?:>|&gt;) ?[A-Z]")


def test_settings_places_in_copy_use_the_one_separator():
    wrong = [f"{path.relative_to(REPO_ROOT).as_posix()}:{number}" for path, lines in _sources()
             for number, line in lines if ASCII_PLACE.search(line)]
    assert not wrong, "Settings 의 자리는 `Settings › <절>` 로 적는다(`>` 가 아니다):\n  " + "\n  ".join(wrong)
