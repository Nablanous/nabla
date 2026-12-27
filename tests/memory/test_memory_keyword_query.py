"""SQLite 키워드 검색의 FTS5 식(D175 — SQLite 가 기본 저장소)과 Postgres 에 넘기는 질의 — DB 없이. FTS5 식은 Postgres `websearch_to_tsquery`
와 같은 질의 문법을 옮기고 따옴표로 감싼 정제한 낱말로만 짓는다(사용자 글이 FTS5 의 연산자 · 열 이름 · 구문 오류가 되지 않는다). 여러 낱말은 OR 로 묶고
BM25 / `ts_rank_cd` 로 많이 겹치는 항목을 위에 올린다. Postgres 쪽은 원문에서 FTS5 가 버리는 무리(요구하는 낱말이 없는 무리)만 같이 뺀다. 두 백엔드의 결과가
같은지는 `test_db_memory_store.py` 의 대조 시험이 잰다."""
from __future__ import annotations

import pytest

from backend.memory.store import fts_match, websearch_query


@pytest.mark.parametrize("query,expected", [
    ("deploy", '("deploy")'),
    ("when is the deploy window", '("deploy" OR "window")'),              # 불용어는 Postgres 의 english 설정처럼 빼고 낱말은 OR 로 묶는다
    ("deploy -holidays", '("deploy" NOT "holidays")'),
    ("deploy window -holidays", '(("deploy" OR "window") NOT "holidays")'),
    ('"deploy window"', '("deploy window")'),
    ("ops or holidays", '("ops") OR ("holidays")'),
    ("Deploy DEPLOY deploy", '("deploy")'),
    ("배포 창", '("배포" OR "창")'),
    ('"unclosed phrase', '("unclosed phrase")'),
    # 구 가운데의 불용어는 본문 색인처럼 자리를 지키고, 앞뒤의 불용어만 뗀다(교차 검토 12차 P2-1)
    ('"launch is ready"', '("launch is ready")'),
    ('"the launch is ready now"', '("launch is ready")'),
    ('launch "is ready"', '("launch" OR "ready")'),
    ('launch -"launch is ready"', '("launch" NOT "launch is ready")'),     # 구 빼기는 구 전체를 뺀다
])
def test_the_query_language_matches_postgres_websearch(query, expected):
    assert fts_match(query) == expected


@pytest.mark.parametrize("query", ["the", "", "   ", "-deploy", '""', "or", "- -", '"to be"', '-"launch is ready"',
                                   "the -holidays", "-a or -b"])
def test_a_query_with_nothing_to_look_for_is_none(query):
    assert fts_match(query) is None
    assert websearch_query(query) is None                                  # Postgres 도 키워드로는 아무것도 찾지 않는다


@pytest.mark.parametrize("query,expected", [
    ("deploy", "deploy"),
    ('deploy window or "release train" -staging', 'deploy or window or "release train" -staging'),
    ("deploy window -holidays", "deploy -holidays or window -holidays"),
    ('launch -"launch is ready"', 'launch -"launch is ready"'),
    ("ops OR holidays", "ops or holidays"),
    # 요구하는 낱말이 없는 무리 — FTS5 처럼 버린다. 그대로 넘기면 "그 낱말이 없는 모든 항목" 이 된다(교차 검토 Codex P3-2)
    ('"launch" or -"launch is ready"', '"launch"'),
    ("ops or -holidays", "ops"), ("-holidays or ops", "ops"), ('"to be" or deploy', "deploy"), ("or deploy or", "deploy"),
])
def test_postgres_gets_the_query_without_the_groups_sqlite_drops(query, expected):
    assert websearch_query(query) == expected


def test_fts5_syntax_in_the_query_stays_plain_words():
    assert fts_match('body: "x" OR NEAR(a b) *') == '("body" OR "x") OR ("near" OR "b")'
    assert fts_match('memory_fts MATCH ^col') == '("memory_fts" OR "match" OR "col")'
    for query in ('a"b', '"', "a AND b NOT c", "{x y}: z", "x + y"):
        out = fts_match(query) or ""
        assert out.count('"') % 2 == 0 and "AND" not in out.replace('"and"', "")
