"""프로브 답 표시 정리 (검토 루프 3 #6) — kimi 가 `• NABLA_PROBE_OK` 로 낸다."""
from __future__ import annotations

from backend.harness_probe import PROBE_TOKEN, _clean_answer, _quoted
from backend.private_text import clip_outside_emails


def test_bullet_and_markdown_lead_is_stripped():
    assert _clean_answer("• NABLA_PROBE_OK") == PROBE_TOKEN
    assert _clean_answer("- **NABLA_PROBE_OK**") == PROBE_TOKEN
    assert _clean_answer("> `NABLA_PROBE_OK`") == PROBE_TOKEN


def test_line_with_token_is_picked_from_chatter():
    text = "\n".join(["Sure, here it is:", "", "```", "NABLA_PROBE_OK", "```", "Done."])
    assert _clean_answer(text) == PROBE_TOKEN


def test_without_token_the_first_line_survives_trimmed():
    assert _clean_answer("\n".join(["  * hello world", "second"])) == "hello world"
    assert _clean_answer("") == ""


def test_decoration_that_belongs_to_an_address_is_kept():
    """D703 - 앞 장식 가운데 메일 로컬 부분에도 드는 글자(`# * - | 백틱`)가 주소에 붙어 있으면 그 주소의 일부다. `#@example.test` 의 `#` 을 벗기면
    `@example.test` 만 남아 화면이 주소로 못 알아보고 그대로 그린다."""
    assert _clean_answer("#@example.test") == "#@example.test"
    assert _clean_answer("• *@example.test") == "*@example.test"
    assert _clean_answer("- owner@example.com") == "owner@example.com"          # 띄어 쓴 장식은 주소가 아니다
    assert _clean_answer("**owner@example.com**") == "**owner@example.com"     # 붙은 `**` 는 로컬 부분째 남고 끝의 장식만 벗긴다


def test_clip_never_cuts_an_address_in_the_middle():
    """D703 - 자를 자리가 주소 안이면 그 주소 끝까지 남긴다. 잘린 주소(`review-owner`)는 화면의 메일 판정을 빠져나가 가림 밖에 남는다."""
    long = "x" * 287 + " review-owner@example.test"
    assert clip_outside_emails(long, 300) == long
    assert clip_outside_emails('"review-owner! workspace"@example.test tail', 10) == '"review-owner! workspace"@example.test'
    assert clip_outside_emails("x" * 400, 300) == "x" * 300
    assert clip_outside_emails("short", 300) == "short"
    assert clip_outside_emails("", 200) == ""
    assert clip_outside_emails("abc owner@example.test", 4) == "abc "                       # 주소 바로 앞에서 자르는 자리는 그대로다
    # 화면의 판정(`\p{L}\p{N}\p{M}`)처럼 국제화 도메인과 결합 문자(데바나가리 모음 기호)가 든 라벨도 주소다
    assert clip_outside_emails("x" * 10 + " owner@例子.公司 tail", 14) == "x" * 10 + " owner@例子.公司"
    assert clip_outside_emails("x" * 10 + " owner@उदाहरण.भारत tail", 14) == "x" * 10 + " owner@उदाहरण.भारत"


BS = chr(92)
QUOTED = f'"review-owner{BS}"workspace! test"@example.test'                       # 따옴표 로컬 부분에 이스케이프된 따옴표가 든 주소


def test_quoted_keeps_a_quoted_local_part_as_it_came():
    """D703 - 답 조각은 `!r` 로 싣지 않는다. `!r` 는 `\\"` 로 역슬래시를 겹쳐 써서 화면이 뒤쪽 `"workspace! test"@…` 만 주소로 집고 `review-owner` 를 날 글로 둔다."""
    assert _quoted(QUOTED) == f'"{QUOTED}"'
    assert BS * 2 not in _quoted(QUOTED)
    assert _quoted("line one\r\nline two\tend") == '"line one line two end"'          # 줄바꿈 · 탭은 빈칸 하나로, 한 줄로 싣는다


def test_clip_widens_an_address_whose_opening_quote_is_escaped():
    """겹친 이스케이프(`"review-owner\\"…"@…`)에서 정규식은 뒤쪽 따옴표 글만 맞힌다 - 자를 자리가 앞머리에 떨어져도 주소 끝까지 남긴다(화면 `quotedStart` 와 같은 규칙)."""
    doubled = f"answered without the token: '\"review-owner{BS}{BS}\"workspace! test\"@example.test'"
    assert clip_outside_emails(doubled, 40) == doubled[:-1]
    assert clip_outside_emails(f"say \"hi\" {doubled}", 12) == "say \"hi\" ans"                     # 앞머리 밖의 자리는 그대로 자른다


def test_clip_keeps_an_outer_quoted_address_that_holds_an_inner_one():
    """바깥 따옴표 주소가 안쪽 주소(`hint@inside.test`)를 품은 채 겹친 이스케이프를 들면 정규식은 안쪽 주소를 먼저 맞힌다 - 넓힌 바깥 주소가 그것을 품어
    하나로 합치므로, 자를 자리가 `review-owner` 위에 떨어져도 바깥 주소 끝까지 남긴다(화면 `splitEmails` 와 같은 규칙)."""
    for escape in (f"{BS}\"", f"{BS}{BS}\""):                                          # RFC 의 `\"` 와 `!r` 가 겹쳐 쓴 `\\"`
        reason = f"answered without the token: '\"hint@inside.test review-owner{escape}workspace! test\"@example.test'"
        assert clip_outside_emails(reason, 50) == reason[:-1], escape
