"""비서가 사람에게 물어야 하는 웹 칸 동작(D595 · D763) - `backend/bot_guard.py` 의 판정. 순수 모듈이라 서버 · 파일 없이 잰다.

종류마다 **걸리는 예**와 **지나가는 예**를 잠근다(양성 · 음성 대조). 이 문은 샌드박스가 아니라 흔한 형태를 잡는 문이다 - 지나가는 예에는 문이 일부러 잡지 않는 것도 든다.
문은 웹 칸에만 있다 - 터미널 제출은 원격 봇도 일반 에이전트처럼 그대로 한다(D595 개정 8, owner 결정 `t2110u`). 묻고 답을 받는 길은 `tests/surface/test_web_tab_questions.py` 가 잰다.
"""
from __future__ import annotations

import pytest

from backend import bot_guard


def test_the_kinds_are_the_four_the_owner_named_and_the_heavier_kind_wins():
    assert bot_guard.KINDS == ("secrets", "payment", "delete", "merge")                    # 앞의 것이 이긴다
    assert set(bot_guard.REASONS) == set(bot_guard.KINDS)


WEB_HELD = [
    ("merge", dict(role="button", name="Merge pull request", url="https://github.com/o/r/pull/1")),
    ("merge", dict(role="button", name="Squash and merge")), ("merge", dict(role="button", name="Confirm merge")), ("merge", dict(role="button", name="Merge")),
    ("delete", dict(role="button", name="Delete repository")), ("delete", dict(role="button", name="Delete this branch")), ("delete", dict(role="link", name="Close account")),
    ("delete", dict(role="button", name="I understand the consequences, delete this repository")), ("delete", dict(role="button", name="Cancel my subscription")),
    ("payment", dict(role="button", name="Pay now")), ("payment", dict(role="button", name="Place order")), ("payment", dict(role="button", name="Complete purchase")),
    ("payment", dict(role="button", name="Subscribe")), ("payment", dict(role="button", name="Pay $19.99")), ("payment", dict(role="button", name="Buy now")),
    ("secrets", dict(role="button", name="Reveal secret")), ("secrets", dict(role="button", name="Generate new token")), ("secrets", dict(role="button", name="Regenerate")),
]
WEB_PASSED = [
    dict(role="button", name="Submit"), dict(role="button", name="Add to cart"), dict(role="button", name="Checkout"), dict(role="button", name="Save"),
    dict(role="button", name="Next"), dict(role="link", name="Merge conflicts guide"), dict(role="link", name="Open pull request"), dict(role="button", name="View deleted files"),
    dict(role="button", name="Sign in"), dict(role="textbox", name="Merge"), dict(role="button", name=""),
]


@pytest.mark.parametrize("kind,args", WEB_HELD)
def test_the_web_door_reads_the_name_of_what_is_pressed(kind, args):
    verdict = bot_guard.classify_web("click", **args)
    assert verdict is not None and verdict.kind == kind, (args, verdict)
    english, korean = verdict.question
    assert english.startswith(f'May I click "{args["name"]}" on ') and english.endswith(bot_guard.REASONS[kind][0])
    assert f'"{args["name"]}" 항목을 눌러도 될까요?' in korean and korean.endswith(bot_guard.REASONS[kind][1]) and verdict.basis.startswith("click|")


@pytest.mark.parametrize("args", WEB_PASSED)
def test_ordinary_buttons_and_lookalikes_pass_the_web_door(args):
    assert bot_guard.classify_web("click", **args) is None, args


def test_typing_into_a_payment_field_is_held_but_other_fields_and_the_typed_text_are_not_read():
    held = bot_guard.classify_web("type", role="textbox", name="Card number", url="https://shop.example/checkout", text="4242 4242 4242 4242")
    assert held.kind == "payment" and "4242" not in "".join(held.question) and "4242" not in held.basis   # 친 글은 물음에 싣지 않는다
    assert held.question[0] == 'May I type into "Card number" on shop.example/checkout? This could spend money.'
    assert bot_guard.classify_web("type", role="textbox", name="CVV").kind == "payment"
    assert bot_guard.classify_web("type", role="textbox", name="Email", text="a@example.com") is None


@pytest.mark.parametrize("url", ["https://github.com/settings/tokens", "https://github.com/settings/keys", "https://console.aws.amazon.com/iam/home#/security_credentials",
                                 "https://dashboard.stripe.com/apikeys", "https://vault.bitwarden.com/", "https://myaccount.google.com/security"])
def test_going_to_or_reading_a_credential_page_is_held(url):
    for action in ("navigate", "open", "read"):
        verdict = bot_guard.classify_web(action, url=url)
        assert verdict is not None and verdict.kind == "secrets", (action, url)


def test_ordinary_addresses_pass_and_the_query_and_user_info_never_enter_the_text():
    for url in ("https://github.com/org/repo/pull/1", "https://example.com/", "http://localhost:3000/dashboard", ""):
        assert bot_guard.classify_web("navigate", url=url) is None, url
    held = bot_guard.classify_web("navigate", url="https://user:pw@github.com/settings/tokens?secret=abc123#frag")
    assert held.kind == "secrets" and not any(word in held.basis + "".join(held.question) for word in ("abc123", "pw", "frag"))
    assert held.question[0].startswith("May I go to github.com/settings/tokens? ")


def test_an_answer_is_bound_to_one_action_on_one_page():
    def click(name: str, number: int = 1):
        return bot_guard.classify_web("click", role="button", name=name, url=f"https://github.com/o/r/pull/{number}").basis

    assert click("  Merge   pull request ") == click("Merge pull request")                 # 빈칸은 하나로 접힌다
    assert len({click("Merge pull request"), click("Merge pull request", 2), click("Squash and merge")}) == 3


def test_a_long_address_is_cut_in_the_question_but_not_in_what_the_answer_covers():
    long = [bot_guard.classify_web("navigate", url="https://github.com/settings/tokens/" + "x" * 400 + end) for end in "ab"]
    assert all(len(verdict.question[0]) < 200 and "…" in verdict.question[0] for verdict in long) and long[0].basis != long[1].basis
