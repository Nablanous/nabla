"""한국어로 물어 기억을 찾는다 — 저장소의 찾기와 세션 꾸러미를 그대로 지난다. 낱말의 규칙은 `test_memory_korean.py` 가 잰다.

PostgreSQL 의 키워드 찾기는 한국어를 낱말 그대로만 맞춘다(문서에 적은 한계). 그래서 여기의 시험은 SQLite 다."""
from __future__ import annotations

import pytest

from backend.memory.models import Caller, SearchQuery, WriteRequest
from backend.memory.store import CANDIDATES, MemoryStore

pytestmark = pytest.mark.parametrize("memdb", ["sqlite"], indirect=True)
ME = Caller()
FACTS = {
    "deploy": "배포는 화요일과 목요일에만 한다. 금요일 배포는 금지다.",
    "pay": "결제 모듈은 토스페이먼츠를 쓰고 환불은 관리자만 할 수 있다.",
    "reset": "테스트 데이터베이스는 매일 새벽 4시에 초기화된다.",
    "commit": "커밋 메시지는 한국어로 쓰고 끝에 마침표를 찍지 않는다.",
    "login": "로그인 오류의 원인은 쿠키의 SameSite 설정이었다.",
    "log": "로그는 30일 뒤에 지운다.",
    "app": "모바일 앱은 플러터로 만든다.",
    "react": "프런트엔드는 React로 만들고 상태는 Zustand를 쓴다.",
    "meeting": "주간 회의는 월요일 오전 10시다. 회의록은 노션에 올린다.",
    "search": "검색기능은 엘라스틱서치 대신 전문검색으로 구현했다.",
    "cache": "캐시가 오래 남아서 문제였다. 배포할 때 비운다.",
    "class": "목요일반 수업은 서울역 근처 강의실에서 한다.",
}


@pytest.fixture
def known(memdb, clock):
    store = MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks=dict, closed_tasks_ttl=0)
    return store, {store.write(ME, WriteRequest(scope="personal", body=body))["id"]: name for name, body in FACTS.items()}


def _names(known, query: str, limit: int = 10) -> list[str]:
    store, names = known
    return [names[r["id"]] for r in store.search(ME, SearchQuery(query=query, mode="keyword", limit=limit))["results"]]


@pytest.mark.parametrize("asked, first", [
    ("언제 배포하지", "deploy"), ("금요일에 배포해도 돼?", "deploy"), ("환불해줘야 하는데", "pay"), ("결제모듈 바꾸려면", "pay"), ("데이터베이스 초기화하는 시간", "reset"), ("테스트DB가 왜 비었지", "reset"),
    ("커밋해줘", "commit"), ("커밋메시지 규칙", "commit"), ("커밋할 때 규칙", "commit"), ("로그인하다가 튕겨", "login"), ("로그를 지워줘", "log"), ("앱을 새로 만들려면", "app"),
    ("React 컴포넌트", "react"), ("zustand 말고 다른 거", "react"), ("주간회의 시간", "meeting"), ("검색 기능 고쳐줘", "search"), ("전문 검색", "search"), ("캐시를 비워야 하나", "cache"),
])
def test_a_question_as_people_write_it_finds_the_memory_first(known, asked, first):
    assert _names(known, asked)[:1] == [first]


def test_a_word_does_not_find_a_longer_word_that_starts_with_it(known):
    assert "class" not in _names(known, "목요일") + _names(known, "서울에서") + _names(known, "강의")
    assert "login" not in _names(known, "로그 삭제") and "log" not in _names(known, "로그인이 안 돼")


def test_quotes_and_left_out_words_are_taken_as_written(known):
    assert _names(known, '"배포하지"') == [] and _names(known, "배포하지 or 커밋해줘") == []
    assert _names(known, "검색기능은 -전문검색으로") == []


def test_an_english_question_keeps_its_order_unless_korean_text_answers_it(known):
    store, names = known
    for name, body in (("often", "Release release release."), ("both", "The release notes list every deploy window of the week and who approved it.")):
        names[store.write(ME, WriteRequest(scope="personal", body=body))["id"]] = name
    assert _names(known, "release window") == [names[r["id"]] for r in store.search(ME, SearchQuery(query="release OR window", mode="keyword"))["results"]]
    assert _names(known, "zustand setup") == ["react"]


def test_a_new_session_gets_the_old_memory_its_first_message_is_about(known, clock):
    """꾸러미도 같은 찾기를 쓴다 — 최근 것에 밀린 오래된 기억이 말끝이 다른 물음으로도 실린다."""
    store, names = known
    clock.advance(days=1)
    for n in range(CANDIDATES):
        store.write(ME, WriteRequest(scope="personal", body=f"Archived inventory entry {n}."))
    pack = store.pack(ME, query="결제모듈 바꾸려면 어떻게 해?", mark_used=False)
    assert [names.get(item.entry["id"]) for item in pack.items][:1] == ["pay"]
