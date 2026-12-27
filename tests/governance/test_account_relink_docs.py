"""계정 폴더 다시 잇기의 문서(D483) - 사용자 가이드가 같은 절에서 서로 다른 폴더 변경 방법을 안내하지 않는다(리뷰 P3).

`Change folder` 가 생긴 뒤에도 가이드에 "폴더를 바꾸려면 새 계정 ID 로 등록하라" 는 옛 문장이 남아 있으면, 새 기능을 읽고 따라가는 사용자에게 불필요한 중복 등록을 권한다.
문서를 읽는 시험은 `tests/governance/` 에 둔다(D475 - 문서만 바꾼 PR 은 이 폴더만 돈다).
"""
from __future__ import annotations

import re

from _paths import REPO_ROOT

GUIDES = REPO_ROOT / "docs" / "guide"


def _paragraphs(name: str) -> list[str]:
    return [p for p in (GUIDES / name).read_text(encoding="utf-8").split("\n\n") if p.strip()]


def test_the_guide_no_longer_tells_users_to_register_a_new_account_to_change_a_folder():
    for guide in sorted(GUIDES.glob("*.md")):
        text = guide.read_text(encoding="utf-8")
        assert not re.search(r"register a new account(?: ID)?\b[^.]*\bdirector", text, re.I), (
            f"{guide.name}: still says to register a new account to change an account's directory")
        assert "To change an account's directory, register" not in text, guide.name


def test_every_sentence_about_changing_an_accounts_directory_points_to_change_folder():
    paragraphs = [p for p in _paragraphs("agents.md") if "change an account's directory" in p.lower()]
    assert paragraphs, "the guide should say how to change an account's directory"
    for paragraph in paragraphs:
        assert "**Change folder**" in paragraph


def test_the_guides_describe_the_change_folder_flow_and_its_limits():
    web = (GUIDES / "agents.md").read_text(encoding="utf-8")
    dev = (GUIDES / "development.md").read_text(encoding="utf-8")
    assert "**Change folder**" in web and "never reads, copies or moves a sign-in" in web
    assert "/api/agent-catalog/accounts/{agent_id}/config_dir" in dev and "browser session" in dev
