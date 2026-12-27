"""팀 실행 카드와 상태 표시의 스타일을 검사한다. 동작 시험은 프런트의 test:node 에서 돈다."""
from __future__ import annotations

import re

from _paths import REPO_ROOT

CARD_FILES = [
    REPO_ROOT / "frontend" / "src" / "components" / "BuildProgress.jsx",
    REPO_ROOT / "frontend" / "src" / "components" / "build" / "RunPanels.jsx",
    REPO_ROOT / "frontend" / "src" / "components" / "ConductorRounds.jsx",
    REPO_ROOT / "frontend" / "src" / "components" / "inbox" / "RunRequestCard.jsx",
]


def test_team_run_cards_have_no_pill_badges_blue_links_or_raw_buttons():
    for path in CARD_FILES:
        src = path.read_text(encoding="utf-8")
        assert "\r" not in src, f"CRLF found in {path.name}"
        assert "link-btn" not in src, f"blue link-btn found in {path.name}"
        assert not re.search(r'className="[^"]*\bchip(?:-warn|-button)?\b', src), f"chip/pill badge found in {path.name}"
        assert not re.search(r'<button[^>]*className="[^"]*\bbtn-(?:primary|secondary|ghost|danger)\b', src), (
            f"raw button class found in {path.name}; use shared Button or ApprovalActions"
        )
        assert not re.search(r'\bbg-acc\b', src), f"blue accent fill found in {path.name}"


def test_running_work_is_drawn_as_one_minimal_monochrome_arc():
    src = (REPO_ROOT / "frontend" / "src" / "components" / "RunningArc.jsx").read_text(encoding="utf-8")
    assert "\r" not in src
    assert "running-arc" in src
    assert "motion-safe:animate-spin" in src
    assert "var(--color-ink)" in src
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", src)
