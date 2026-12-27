"""한국어 낱말의 몸통과 꼴(`backend/memory/korean.py`) — 저장소 없이 글자만 본다. 찾기에서의 쓰임은 `test_db_memory_korean.py` 가 잰다."""
from __future__ import annotations

import sqlite3

import pytest

from backend.memory import korean


@pytest.mark.parametrize("word, stem", [
    # 조사
    ("배포를", "배포"), ("목요일로", "목요일"), ("서울에서", "서울"), ("서버들에서는", "서버"), ("언제부터인지", "언제"), ("전문가도", "전문가"), ("이미지로는", "이미지"),
    # 하다 · 되다
    ("배포하지", "배포"), ("배포할까", "배포"), ("배포했는데", "배포"), ("커밋해줘", "커밋"), ("초기화되나", "초기화"), ("확인해주세요", "확인"), ("필요한", "필요"),
    # 한 글자 이름씨는 헷갈리지 않는 조사만 뗀다
    ("앱을", "앱"), ("앱은", "앱"), ("속도", "속도"), ("회의", "회의"), ("결과", "결과"), ("평가", "평가"),
    # 조사도 말끝도 아닌 것
    ("같은", "같은"), ("가을", "가을"), ("마을", "마을"), ("통해", "통해"), ("위한", "위한"), ("북한", "북한"), ("아이디어", "아이디어"), ("데이터베이스", "데이터베이스"),
    # 숫자가 앞에 선 낱말, 한글이 아닌 낱말
    ("10시에", "10시"), ("2026년에", "2026년"), ("deploying", "deploying"), ("429", "429"), ("デプロイ", "デプロイ"),
])
def test_the_stem_of_a_word(word, stem):
    assert korean.stem(word) == stem


def _finds(asked: str, body: str) -> bool:
    """색인과 같은 토크나이저의 표에 글 하나를 넣고 묻는다 — 물은 낱말이 모두 맞아야 참이다."""
    with sqlite3.connect(":memory:") as c:
        c.execute("CREATE VIRTUAL TABLE t USING fts5(body, tokenize = 'porter unicode61')")
        c.execute("INSERT INTO t VALUES (?)", (body,))
        return all(c.execute("SELECT count(*) FROM t WHERE t MATCH ?", (korean.match(forms),)).fetchone()[0] for _typed, forms in korean.terms(asked.lower().split()))


@pytest.mark.parametrize("asked, body", [
    ("배포", "배포한다"), ("배포하지", "배포는 화요일"), ("배포할까", "금요일 배포를 막는다"), ("초기화하는", "매일 초기화된다"), ("월요일", "회의는 월요일이다"), ("휴가", "첫째 주가 휴가다"),
    ("담당자", "담당자들에게만 보낸다"), ("요일", "요일마다 다르다"),
    # 띄어쓰기
    ("결제모듈", "결제 모듈은 하나다"), ("커밋 메시지", "커밋메시지는 짧게"), ("자동배포해줘", "자동 배포를 쓴다"), ("접근권한을", "접근 권한은 관리자만"), ("주간회의", "주간 회의는 월요일"),
    ("앱배포", "앱 배포는 수요일"),
    # 몸통 끝이 조사처럼 보이는 낱말
    ("고양이", "고양이를 키운다"), ("전문가", "전문가는 셋이다"), ("해상도", "해상도를 낮춘다"), ("바나나", "바나나를 산다"), ("콜백함수", "콜백함수는 하나다"),
    # 한 글자 낱말
    ("앱", "앱은 하나다"), ("셸을", "셸에서 돌린다"),
    # 영어와 섞인 낱말
    ("api", "API를 부른다"), ("api를", "the API returns"), ("테스트db가", "테스트 DB는 비어 있다"), ("테스트 db", "테스트DB를 지운다"), ("commit", "commit했다"), ("s3에", "백업은 S3다"),
])
def test_the_same_word_is_found_however_it_is_written(asked, body):
    assert _finds(asked, body)


@pytest.mark.parametrize("asked, body", [
    ("목요일", "목요일반 수업"), ("서울에서", "서울역 근처"), ("로그", "로그인 오류"), ("로그를", "로그인 오류"), ("프로", "프로젝트 이름"), ("강의", "강의실 위치"), ("데이터", "데이트 장소"),
    ("회", "회의는 월요일"), ("앱", "앱스토어 심사"), ("이미지", "이미 지웠다"), ("결제모듈", "결제는 모듈마다"), ("api", "apiary"),
])
def test_another_word_that_starts_the_same_is_not_found(asked, body):
    assert not _finds(asked, body)


def test_filler_words_count_only_when_there_is_nothing_else():
    assert [typed for typed, _forms in korean.terms(["커밋할", "때", "어떻게", "해"])] == [{"커밋할"}]
    assert [typed for typed, _forms in korean.terms(["어떻게", "해"])] == [{"어떻게"}, {"해"}]


def test_words_with_one_stem_count_once():
    assert [typed for typed, _forms in korean.terms(["배포를", "배포해도", "배포"])] == [{"배포를", "배포해도", "배포"}]


def test_a_long_text_widens_only_its_first_words():
    """새 대화의 긴 첫 말이 질의를 끝없이 키우지 않는다 — 뒤의 낱말은 적은 그대로 찾는다."""
    words = [f"{chr(ord('가') + n)}나다" for n in range(0, 28 * 40, 28)]
    widened = [len(forms) > 1 for _typed, forms in korean.terms(words)]
    assert widened == [True] * korean.EXPANDED + [False] * (len(words) - korean.EXPANDED)


def test_nothing_a_person_types_breaks_the_query():
    """낱말은 `\\w+` 로 가른 것이라 따옴표 · 별표가 없다. 어떤 낱말이 와도 FTS5 가 읽는 식이 된다."""
    for word in ("가", "가" * 200, "ㅋㅋㅋ", "ㅠㅠ배포", "배포ㅠㅠ", "a가", "_", "__배포", "１２시", "한글abc한글123", "é배포", "漢字를", "😀"):
        assert isinstance(_finds(word, "배포"), bool)


@pytest.mark.parametrize("word, latin", [("nabla의", "nabla"), ("api를", "api"), ("nabla", None), ("배포를", None), ("테스트db", None), ("a가", None)])
def test_the_english_part_of_a_word_with_a_particle(word, latin):
    assert korean.latin(word) == latin
