"""추적되는 텍스트 파일에 날 방향 제어 · 폭 없는 글자 · 태그 문자가 새로 생기지 않는다(D592 · agent-comms §8.2).

이런 글자는 리뷰 화면에서 안 보이고(Trojan Source) 코드 보기를 속인다. 도구가 소스의 이스케이프 글을 날 글자로 풀어 쓴 일도 있었다 — 필요하면 `chr(코드)` 나
정수 범위(`backend/text_clean.py`)로 적는다. 이 시험을 넣을 때 이미 그런 글자를 가진 파일은 `GRANDFATHERED` 에 그 수와 함께 적었다 — 수는 줄기만 한다(래칫):
늘면 빨갛고, 줄면 숫자를 낮추라고 빨갛다. 파일 머리의 BOM 하나는 인코딩 표지라 세지 않는다.
"""
from __future__ import annotations

import re
import subprocess

from _paths import REPO_ROOT
from _optional import withheld

_RANGES = ((0x202A, 0x202E), (0x2066, 0x2069), (0x200B, 0x200F), (0x2060, 0x2064), (0xFEFF, 0xFEFF), (0x061C, 0x061C), (0x180E, 0x180E),
           (0xE0000, 0xE007F))
_HIDDEN = re.compile("[" + "".join(
    rf"\U{low:08x}" if low == high else rf"\U{low:08x}-\U{high:08x}"
    for low, high in _RANGES
) + "]")
#: 이 시험을 넣을 때(2026-11-07, dev `f09adf8a`) 이미 날 글자를 가진 파일 → 그 수. 고치면 숫자를 낮추거나 줄을 지운다
GRANDFATHERED = {
    "backend/agent_prompts.py": 1, "backend/notifications.py": 6,
    "frontend/tests/audit-activity.spec.js": 1, "frontend/tests/lobby-shared-views.spec.js": 6,
    "tests/model/test_pa_wake_http.py": 1, "tests/model/test_people_store.py": 3,
    "tests/model/test_platform_recommend.py": 1, "tests/model/test_tenancy_orgs_store.py": 3, "tests/surface/test_account_login.py": 2,
    "tests/surface/test_runs_audit_memory_copy_logic.py": 4,
    # D685 M2 모노레포 runtime/ 흡수 시 상류에서 이미 보유하던 테스트·계약 문자열(래칫 유지)
    "runtime/apps/server/src/nabla/NablaThreadApi.test.ts": 2,
    "runtime/apps/web/src/components/terminal/terminalInputWriter.test.ts": 1,
    "runtime/apps/web/src/nabla/agentPicker.logic.test.ts": 2,
    "runtime/apps/web/src/projectIconOptions.test.ts": 2,
    "runtime/packages/client-runtime/src/state/terminalSession.test.ts": 1,
    "runtime/packages/contracts/src/nabla.test.ts": 2,
    "runtime/packages/contracts/src/nabla.ts": 7,
    "runtime/packages/provider-core/src/server/textGenerationUtils.test.ts": 3,
    "runtime/packages/shared/src/textDirection.ts": 1,
    "runtime/scripts/scenarios/terminal-large-paste-reaches-program.e2e.ts": 2,
    # 원본의 휴대폰 앱을 그대로 들인 사본(D833) - 가족 이모지를 재는 시험의 글과 글자 묶음 하나다
    "mobile/app/modules/engine-review-diff/android/src/test/java/expo/modules/enginereviewdiff/ReviewDiffCodeLayoutTest.kt": 6,
    "mobile/app/modules/engine-review-diff/tests/android/src/test/kotlin/expo/modules/enginereviewdiff/ReviewDiffTokenDecodeTest.kt": 6,
    "mobile/app/modules/engine-review-diff/tests/ios/geometry.swift": 3,
    "mobile/app/modules/engine-review-diff/tests/ios/main.swift": 3,
    "mobile/app/modules/engine-review-diff/tests/ios/row-decode.swift": 3,
    "mobile/app/modules/engine-review-diff/tests/ios/token-decode.swift": 3,
    "mobile/app/scripts/generate-highlights.mts": 2,
}
_SKIP = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".woff", ".woff2", ".ttf", ".otf", ".zip", ".pdf", ".exe", ".dll", ".pyc")


def hidden_count(text: str) -> int:
    """글 → 날 방향 제어 · 폭 없는 글자 · 태그 문자의 수. 맨 앞의 BOM 하나는 세지 않는다."""
    if text.startswith(chr(0xFEFF)):
        text = text[1:]
    return len(_HIDDEN.findall(text))


_PCRE_PATTERN = "[" + "".join(
    rf"\x{{{low:X}}}" if low == high else rf"\x{{{low:X}}}-\x{{{high:X}}}"
    for low, high in _RANGES
) + "]"


def _tracked() -> dict[str, int]:
    # git grep -P (UTF-8 PCRE2) 로 후보 파일만 먼저 추리면 Windows 에서 4,500개 파일을 일일이 열지 않아도 된다.
    # PCRE2 미지원 환경(종료 코드 0/1 외)에서는 `git ls-files -z` 전수 스캔으로 자동 폴백한다.
    grep = subprocess.run(
        ["git", "grep", "-l", "-z", "-P", _PCRE_PATTERN],
        cwd=REPO_ROOT,
        capture_output=True,
    )
    if grep.returncode in (0, 1):
        names = grep.stdout.split(b"\0")
    else:
        names = subprocess.run(["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=True).stdout.split(b"\0")
    found: dict[str, int] = {}
    for raw in names:
        rel = raw.decode("utf-8", "replace")
        if not rel or rel.lower().endswith(_SKIP):
            continue
        try:
            data = (REPO_ROOT / rel).read_bytes()
        except OSError:
            continue
        if data.isascii():
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        count = hidden_count(text)
        if count:
            found[rel] = count
    return found


def test_no_tracked_text_file_gains_raw_hidden_characters():
    found = _tracked()
    grew = {rel: count for rel, count in found.items() if count > GRANDFATHERED.get(rel, 0)}
    assert not grew, ("These files hold raw bidi, zero-width or tag characters. Write them as chr(code) or code point ranges "
                      f"(see backend/text_clean.py), never as raw characters: {grew}")
    # 공개판이 일부러 싣지 않는 파일(팀 · MCP · Del 의 시험)은 줄어든 것이 아니라 없는 것이다(D663) - dev 트리에서는 그대로 잰다
    shrank = {rel: (count, found.get(rel, 0)) for rel, count in GRANDFATHERED.items() if found.get(rel, 0) < count and not withheld(rel)}
    assert not shrank, f"Fewer raw hidden characters than recorded - lower GRANDFATHERED (recorded, now): {shrank}"


def test_negative_control_the_counter_sees_each_range_and_skips_a_leading_bom():
    assert hidden_count("plain text · 한글 · émoji ✓") == 0
    assert hidden_count(chr(0xFEFF) + "x") == 0 and hidden_count("x" + chr(0xFEFF)) == 1
    for low, high in _RANGES:
        assert hidden_count("a" + chr(low) + "b" + chr(high)) == 2
        for point in range(low - 1, high + 2):
            expected = any(start <= point <= end for start, end in _RANGES)
            assert hidden_count("x" + chr(point)) == expected, f"U+{point:04X}"
