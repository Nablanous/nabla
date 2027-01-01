"""기억 저장소 — 쓰기(중복 합치기) · 읽기 · 검색 · 잊기 · 상태 · 쇠퇴 · 꾸러미(D175).

정본은 `backend/db.py` 의 `memory_entries`(항목) · `memory_revisions`(값의 판 — 읽기의 정본, D544) · `memory_sources`(쓰기마다의 출처) · `memory_vectors`(임베딩)다. **백엔드는 둘이다**
(2026-10-13 제품 결정 — `backend/memory/database.py`): 기본은 데이터 뿌리의 SQLite 파일 하나(설치 없음)이고, Nabla 의 데이터베이스가
PostgreSQL 이면 그곳(Team · 클라우드 등급)이다. 같은 코드가 둘을 지나고 다른 자리는 `dialect` 로 가른다 — 키워드 검색은 Postgres 전문 검색
(트리거가 채우는 판의 `search_tsv` + GIN) 또는 SQLite FTS5(`memory_revision_fts`, 0005 의 트리거), 의미 검색은 pgvector 또는 BLOB 벡터 + 프로세스 안
코사인이다. 마이그레이션 전의 DB 에서는 `MemoryUnavailable` 이다. **의미 검색은 opt-in 이다**(2026-10-13 제품 결정) — 임베딩 제공자의 기본은 `none` 이라 키워드 검색만 돌고
(`embeddings.py`), 제공자를 골라도 DB 에 pgvector 가 없으면 의미 검색만 꺼진다. 제공자를 나중에 켜면 `backfill` 이 이미 있는 항목의 벡터를
채운다(서버의 수명 작업 — `backend/memory/backfill.py`). DB 연결이 끊기면 어느 호출이든 `MemoryUnavailable`(503)이다 — 기억은 선택
기능이라 run 을 실패시키지 않는다. 임베딩 끝점을 기다리는 동안에는 DB 연결을 쥐지 않는다 — 느린 끝점이 연결 풀을 묶지 않게(교차 검토
10차 R10-P3-1). 쓰기의 임베딩은 원문을 커밋한 뒤 작업 큐가 돌린다(`jobs.py`, D544).

빌린 생각 — 코드는 옮기지 않았다(PR 본문의 비교표):
- **쓰기 때의 ADD-or-MERGE 와 메아리 방지**(Mem0 2.x 의 해시 중복 제거 + AgentMemory 식 메아리 거르기). 모델을 부르지 않는다(#37 §8.4).
  원문 해시(`models.normalize` — NFC · 줄 끝 · 앞뒤 공백)가 같고 이 세션에 꾸러미로 실어 준 항목이 아니면 본문은 그대로 두고 출처 한 줄을
  더하며 `support` 는 그 항목에 쓴 서로 다른 세션 수다. 정규화 일치(`models.echo_normalize` — 공백 · 대소문자 · 문장 끝 구두점 · 글머리 ·
  꾸러미 머리말)나 같은 범위 안의 근접 중복(`models.is_echo` — 기호 · 연산자 · 숫자 · 부정이 바뀌지 않은 문장), 또는 이미 이 세션에 주입된
  기억의 되쓰기는 새 항목을 만들지 않고 기존 `id` 를 돌려주며 `support` 를 부풀리지 않는다.
- **키워드(OR + BM25) + 벡터의 혼합 검색과 RRF**(Zep/Graphiti 의 하이브리드 검색 — Cormack 외 2009 의 Reciprocal Rank Fusion, k=60).
  키워드 검색은 정제한 낱말을 OR 로 찾고 BM25(SQLite FTS5 `bm25()`, PostgreSQL `ts_rank_cd()`)로 낱말이 많이 · 드물게 맞은 항목을
  먼저 올린다.
- **꾸러미 순위의 관련도 · 최근성 · 중요도**(Generative Agents 의 검색 점수 — 최근성은 시간당 0.995 감쇠). 확정이 후보보다 먼저다.
- **사실(`semantic`)과 있었던 일(`episodic`)의 구분**(LangMem · CoALA 의 기억 종류).

동시성: 같은 (범위, 열쇠, 종류)의 쓰기는 Postgres 권고 잠금(`pg_advisory_xact_lock`)으로 줄을 세우고, 상태를 보고 바꾸는 호출(합치기 ·
잊기 · 상태 바꿈)은 그 행을 `FOR UPDATE` 로 잠근 채 판단한다 — 확인과 변경 사이에 사람의 확정이 끼어 에이전트가 확정 항목을 지우거나
확정을 되돌리는 길이 없다(교차 검토 P0-2). 쇠퇴의 UPDATE 는 Read Committed 의 재평가로 같은 행의 새 판을 다시 잰다. SQLite 는 쓰기
트랜잭션을 `BEGIN IMMEDIATE` 로 연다(`database.writing`) — 쓰는 쪽이 처음부터 데이터베이스의 쓰기 잠금을 쥐어 같은 일을 한다.
"""
from __future__ import annotations

import dataclasses
import functools
import hashlib
import heapq
import json
import logging
import math
import operator
import re
import sys
import threading
import time
from array import array
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from backend import audit, db
from backend.db import memory_entries as E
from backend.db import memory_links as L
from backend.db import memory_requests as Q
from backend.db import memory_revisions as R
from backend.db import memory_sources as S
from backend.db import memory_vectors as V
from backend.memory import budget as budget_book
from backend.memory import database as memdb
from backend.memory import embeddings, jobs, korean, locks, policy, revisions
from backend.memory import settings as memory_settings
from backend.memory.models import (CATEGORY_TAG_PREFIX, CATEGORY_TAGS, CORE_SCOPES, READ_ONLY, SEARCH_LIMIT_MAX, TAGS_MAX, Caller, Echo, MemoryConflict,
                                   MemoryDenied, MemoryInvalid, MemoryNotFound, MemoryQuotaExceeded, MemoryUnavailable, SearchQuery, SemanticUnavailable,
                                   TierOff, WriteRequest, body_hash, category_of, check_agent, check_categories, check_importance, check_instant, check_kind,
                                   check_org_id, check_owner_agent_id, check_place, check_request_id, check_scope, check_tags, check_task_id,
                                   check_workspace_id, checked_request, echo_normalize, injection_suspect, merge_category_tag, new_id, valid_id)

_log = logging.getLogger("nabla.memory")

RRF_K = 60
CANDIDATES = 50                # 혼합 검색 · 꾸러미가 각 목록에서 가져오는 수
DECAY_INFERRED = timedelta(days=30)
DECAY_SUPPORTED = timedelta(days=90)
SUPPORTED = 3                  # 서로 다른 세션 셋 이상이 쓴 후보는 90일
DECAY_TASK_CLOSED = timedelta(days=14)
PURGE_RETIRED = timedelta(days=30)
STALE_CONFIRMED = timedelta(days=180)
DECAY_EVERY = 3600.0           # 전체 쇠퇴는 한 프로세스에서 한 시간에 한 번 — 그 사이의 만료 후보는 `_expired` 조건이 거른다
CLOSED_TASKS_TTL = 30.0        # 닫힌 Inbox Task 목록(파일을 읽는다)을 기억하는 시간 — 조회마다 Inbox 를 다 읽지 않는다
_DEADLINE_STATES = {"57014", "55P03"}   # query_canceled(statement_timeout) · lock_not_available(lock_timeout)
RECENCY_PER_HOUR = 0.995
TEAM_CANDIDATES = 5            # 꾸러미에 싣는 공유 범위 후보의 상한(#37 §8.5) — 동료의 세션이 읽은 바깥 글이 기억을 거쳐 내 프롬프트로 들어오는 길을 좁힌다
HNSW_MAX_DIM = 2000            # pgvector 의 HNSW 가 `vector` 에 거는 차원 상한
BACKFILL_BATCH = 64            # 벡터 채우기 한 번에 임베딩하는 항목 수(끝점 요청 하나)
MARK_SECONDS = 2.0             # 찾아 준 항목을 쓰인 것으로 적는 문장의 상한(PostgreSQL) — 검색의 답을 오래 붙잡지 않는다
DECAY_BATCH = 2000             # 쇠퇴 한 차례가 판을 더하는 항목 수 — 쓰기 잠금을 오래 쥐지 않는다. 남은 것은 다음 차례에 간다(그 사이에는 `_expired` 조건이 거른다)
TEMPORAL_OFF = "Dates and past views are part of temporal memory, which is off"
KNOWN_AT_SKEW = timedelta(seconds=5)    # 시계가 조금 어긋난 호출자의 `known_at` 은 지금으로 받는다 — 더 먼 미래는 거절한다(PRD §7)
REQUEST_KEEP = timedelta(days=7)        # 멱등 키를 기억하는 기간 — 재전송의 창이다
CONNECTION_ENTRIES_MAX = 5000           # 연결 하나가 쓴 살아 있는 기억의 상한(D550) — 한 사람이 쓰는 양으로는 닿지 않고, 샌 열쇠 · 고장 난 에이전트의 홍수는 여기서 멈춘다
PGVECTOR_MISSING = "pgvector is not installed in this database (a superuser must run CREATE EXTENSION vector, then restart Nabla)"
# 공유 자리의 검색어는 주인의 임베딩 끝점으로 보내지 않는다(D599, `MemoryStore._keyword_only`) — 의미 검색의 거절 문장과 섞어 찾기의 `semantic` 까닭
KEYWORD_ONLY = "Semantic search is off in a shared session. Use keyword search"
KEYWORD_ONLY_NOTE = "keyword only: a shared session's search words stay off the owner's embedding endpoint"
# 전문 검색 설정 — 0005 의 트리거가 판의 `search_tsv` 를 채울 때와 같은 설정이어야 한다. english 는 영어 낱말을 어간으로 접고 한글
# 낱말은 그대로 둔다.
_TS_CONFIG = sa.literal_column("'english'")

# 항목의 머리 — 논리 id · 범위의 열쇠 · 출처 · 운영 칸
_HEAD = list(E.c)
# 읽기의 행 — 본문 · 상태 · 꼬리표 · 중요도는 그 시점의 판(`memory_revisions`)에서 온다(D544). 머리의 같은 칸은 관리 표시용 사본이다. 같은 이름으로 내므로 아래 코드는 어느 쪽인지 모른 채 `r.body` 를 읽는다
_ROW = [*(c for c in _HEAD if c.name not in revisions.PAYLOAD), *(R.c[name] for name in revisions.PAYLOAD), R.c.memory_id, R.c.revision_id, R.c.valid_from, R.c.valid_to,
        R.c.recorded_at, R.c.temporal_origin]
_VIEW = E.join(R, R.c.memory_id == E.c.id)
_CONFIRMED_REVISION = R.alias("confirmed_revision")       # `_VIEW` 안에서도 따로 재는 판 — 별칭이 없으면 바깥 판과 묶인다
_WORD = re.compile(r"\w+")
# SQLite FTS5 질의에서 빼는 낱말 — PostgreSQL 의 english 설정이 쓰는 Snowball 영어 불용어 목록과 같다. 두 백엔드의 키워드 검색이 같은
# 질의에 같은 낱말을 고르게(예: "when is the deploy window" → deploy · window)
_STOPWORDS = frozenset("""
i me my myself we our ours ourselves you your yours yourself yourselves he him his himself she her hers herself it its itself they them
their theirs themselves what which who whom this that these those am is are was were be been being have has had having do does did doing
a an the and but if or because as until while of at by for with about against between into through during before after above below to
from up down in out on off over under again further then once here there when where why how all any both each few more most other some
such no nor not only own same so than too very s t can will just don should now
""".split())


_QUERY_PART = re.compile(r'(-?)"([^"]*)"?|(\S+)')                      # (빼기)"구" 또는 맨 낱말
_HANGUL_WORD = re.compile(r"[가-힣]{2,32}")
_KOREAN_LOCATIVES = ("에", "에는", "에서", "에서는", "에게", "에게는")
_KOREAN_PARTICLES = (*_KOREAN_LOCATIVES, "으로는", "로는", "으로", "로", "은", "는", "이", "가", "을", "를", "의")
_KOREAN_SUFFIXES = sorted(_KOREAN_PARTICLES, key=len, reverse=True)


def _words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOPWORDS]


def _korean_particles(stem: str) -> tuple[str, ...]:
    final = (ord(stem[-1]) - ord("가")) % 28
    direction = "로" if final in (0, 8) else "으로"  # 받침이 없거나 ㄹ 받침
    case = ("은", "이", "을") if final else ("는", "가", "를")
    return (*case, *_KOREAN_LOCATIVES, direction, direction + "는", "의")


def _korean_stem(word: str) -> str:
    """조사만 뗀 낱말 — 글끼리 견줄 때(거의 같은 기억인가) 쓴다. 말끝까지 떼면 `한다` 와 `하지 않는다` 가 가까워진다. 찾을 때의 꼴은 `korean.py` 다."""
    for suffix in _KOREAN_SUFFIXES:
        if len(word) >= len(suffix) + 2 and word.endswith(suffix):
            stem = word[:-len(suffix)]
            if suffix in _korean_particles(stem):
                return stem
    return word


def _recall_terms(text: str) -> list[tuple[set[str], set[str]]]:
    """일반 질의의 낱말마다 (적은 그대로, 함께 찾을 한국어 꼴들) — `korean.terms`. 따옴표 · 제외 · OR 를 명시한 질의는 기존 FTS 식으로만 찾는다."""
    if '"' in text or any(part.startswith("-") or part.lower() == "or" for part in text.split()):
        return []
    return korean.terms(_words(text))


def _plain_terms(text: str) -> tuple[list[set[str]], set[str]]:
    """색인 없이 견줄 낱말 — (찾는 낱말마다의 변형 묶음, 뺄 낱말). 사람이 잠근 기억을 찾는 자리에서만 쓴다(D785). 따옴표 · OR 는 낱말로 푼다."""
    terms = [korean.plain(forms) for _exact, forms in _recall_terms(text)]
    if terms:
        return terms, set()
    groups = _query_groups(text)
    wanted, unwanted = ({word for group in groups for part in group[side] for word in part.strip('"').split()} for side in (0, 1))
    return [{word} for word in sorted(wanted)], unwanted


def _phrase_words(text: str) -> list[str]:
    """구(따옴표) 안의 낱말 — 본문 색인(FTS5 `porter unicode61`)은 불용어도 색인하므로 구 가운데의 불용어는 그대로 둔다. 빼면
    `"launch is ready"` 가 `"launch ready"` 가 되어 그 원문을 놓치고 is 가 없는 다른 글을 찾는다(교차 검토 12차 P2-1). Postgres 처럼 앞뒤의
    불용어는 뗀다(그 자리에는 위치 조건이 없다) — 불용어뿐인 구는 찾을 것이 없다. 남는 차이 하나: Postgres 는 구 가운데의 불용어 자리를 아무
    낱말 하나로 보고(`'launch' <2> 'readi'`), FTS5 는 그 낱말 그대로를 찾는다."""
    words = _WORD.findall(text.lower())
    while words and words[0] in _STOPWORDS:
        words.pop(0)
    while words and words[-1] in _STOPWORDS:
        words.pop()
    return words


def _query_groups(text: str) -> list[tuple[list[str], list[str], list[str], list[str]]]:
    """질의를 `or` 로 가른 무리마다 (FTS5 양수 항, FTS5 음수 항, Postgres 양수 항, Postgres 음수 항). 두 백엔드가 같은 분해를 쓴다 —
    어느 무리를 버릴지와 양수 · 음수 항의 짝이 한 곳에서 정해진다(`fts_match` · `websearch_query`)."""
    groups: list[tuple[list[str], list[str], list[str], list[str]]] = [([], [], [], [])]
    for m in _QUERY_PART.finditer(text):
        negated, phrase, bare = m.group(1), m.group(2), m.group(3)
        fts_pos, fts_neg, pg_pos, pg_neg = groups[-1]
        if phrase is not None:
            words = _phrase_words(phrase)
            if words:
                q = '"' + " ".join(words) + '"'
                if negated:
                    fts_neg.append(q)
                    pg_neg.append(f"-{q}")
                else:
                    fts_pos.append(q)
                    pg_pos.append(q)
            continue
        if bare.lower() == "or":
            groups.append(([], [], [], []))
            continue
        is_neg = bare.startswith("-")
        for word in _words(bare):
            if is_neg:
                fts_neg.append(f'"{word}"')
                pg_neg.append(f"-{word}")
            else:
                fts_pos.append(f'"{word}"')
                pg_pos.append(word)
    return groups


def fts_match(text: str) -> Optional[str]:
    """SQLite FTS5 의 MATCH 식 — 정제한 낱말을 OR 로 묶고 BM25(`bm25(memory_revision_fts)`)로 순위를 매긴다(PostgreSQL `websearch_query` +
    `ts_rank_cd` 와 같은 의미): `"따옴표"` 는 구(이어진 낱말 — 가운데의 불용어는 자리를 지킨다, `_phrase_words`), `-낱말` 은 그 낱말이,
    `-"구"` 는 그 구가 든 항목을 뺀다. FTS5 에서 `NOT` 은 `OR` 보다 먼저 묶이므로 양수 항이 둘 이상이고 음수 항이 있으면 양수 OR 묶음을
    괄호로 감싼 뒤 `NOT` 을 붙인다(`(("a" OR "b") NOT "c")`). 남는 양수 항이 없으면 None."""
    parts = []
    for fts_pos, fts_neg, _pg_pos, _pg_neg in _query_groups(text):
        if not fts_pos:
            continue
        pos = list(dict.fromkeys(fts_pos))
        neg = list(dict.fromkeys(fts_neg))
        pos_expr = " OR ".join(pos)
        if neg:
            if len(pos) > 1:
                pos_expr = f"({pos_expr})"
            expr = pos_expr + "".join(f" NOT {w}" for w in neg)
        else:
            expr = pos_expr
        parts.append(f"({expr})")
    return " OR ".join(parts) or None


def websearch_query(text: str) -> Optional[str]:
    """PostgreSQL `websearch_to_tsquery` 에 넘길 질의 — 정제한 양수 항을 `or` 로 이어 한 낱말이라도 맞으면 찾고 `ts_rank_cd` 로 많이 맞은
    항목을 먼저 올린다(SQLite FTS5 `bm25()` 와 같다). `websearch_to_tsquery` 도 부정이 `or` 보다 강하게 묶이므로(`a or b -c` → `a | (b & !c)`),
    무리 안의 음수 항은 각 양수 항에 붙여(`a -c or b -c`) 무리 전체에서 그 낱말 · 구를 빼게 한다. 양수 항이 없는 무리(빼기만 · 불용어만)는
    SQLite 처럼 버린다(교차 검토 Codex P3-2)."""
    kept = []
    for _fts_pos, _fts_neg, pg_pos, pg_neg in _query_groups(text):
        if not pg_pos:
            continue
        pos = list(dict.fromkeys(pg_pos))
        neg = list(dict.fromkeys(pg_neg))
        neg_tail = "".join(f" {w}" for w in neg)
        kept.append(" or ".join(f"{p}{neg_tail}" for p in pos))
    return " or ".join(kept) or None


@dataclass(frozen=True)
class InboxState:
    """Inbox 에서 읽은 것 — 닫힌 Task(→ 닫힌 때)와, 읽지 못했고 이전 값도 없어 열렸는지 닫혔는지 모르는 Task(`unknown`)."""
    closed: dict[str, datetime]
    unknown: frozenset[str] = frozenset()


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"


def _vector_param(name: str, vec: list[float]) -> sa.ColumnElement:
    return sa.cast(sa.bindparam(name, _vector_literal(vec), type_=sa.Text), db.Vector(len(vec)))


def _distance(vec: list[float]) -> sa.ColumnElement:
    """코사인 거리 — 열을 `vector(N)` 로 캐스트해 차원별 부분 HNSW 색인(`_ensure_vector_index`)의 식과 같은 꼴로 쓴다."""
    return sa.cast(V.c.embedding, db.Vector(len(vec))).op("<=>", return_type=sa.Float)(_vector_param("qv", vec))


def _unit(vec: list[float]) -> list[float]:
    n = math.sqrt(math.fsum(x * x for x in vec)) or 1.0
    return [x / n for x in vec]


def _vector_blob(vec: list[float]) -> bytes:
    """SQLite 의 벡터 — 길이를 1 로 맞춘 float32 의 little-endian 바이트. 코사인이 곧 내적이 된다(`_semantic_scan`)."""
    arr = array("f", _unit(vec))
    if sys.byteorder == "big":
        arr.byteswap()
    return arr.tobytes()


def _blob_vector(blob: bytes) -> array:
    arr = array("f")
    arr.frombytes(bytes(blob))
    if sys.byteorder == "big":
        arr.byteswap()
    return arr


def _same_dim(vec: list[float]) -> sa.ColumnElement:
    """`dim = N` — 부분 색인의 조건과 같아야 해서 정수를 SQL 에 그대로 적는다(값은 `len()` 이라 글이 섞이지 않는다)."""
    return V.c.dim == sa.literal_column(str(int(len(vec))))


# UTC 의 시각 — 시간대가 없으면 UTC 로 보고, 있으면 UTC 로 바꾼다. SQLite 는 시각을 시간대 없는 글자로 저장 · 비교하므로(SQLAlchemy 는
# 필드를 그대로 적는다) `since=…+09:00` 같은 값을 바꾸지 않으면 저장된 UTC 와 아홉 시간 어긋난다. 몸은 `revisions.aware` 하나다(같은 글자의 사본을 두지 않는다)
_aware = revisions.aware


def _iso_exact(value: Optional[datetime]) -> Optional[str]:
    """시간축의 값 — 초로 자르면 같은 초의 판이 구별되지 않는다."""
    v = _aware(value)
    return v.isoformat(timespec="microseconds").replace("+00:00", "Z") if v else None


def _iso(value: Optional[datetime]) -> Optional[str]:
    v = _aware(value)
    return v.isoformat(timespec="seconds").replace("+00:00", "Z") if v else None


def _has_person_confirmed_revision() -> sa.ColumnElement:
    """사람이 확정한 판이 살아 있는 항목(예약된 판 포함). 머리의 `status` 로 재면 안 된다 — 머리는 쓸 때의 모습이라 예약된 판이 발효돼도 그대로다(D545)."""
    return sa.exists().where(_CONFIRMED_REVISION.c.memory_id == E.c.id, _CONFIRMED_REVISION.c.invalidated_at.is_(None), _CONFIRMED_REVISION.c.status == "confirmed")


def _expired(now: datetime, closed: Optional[Sequence[str]] = (), unknown: Sequence[str] = ()) -> sa.ColumnElement:
    """쇠퇴 기한이 지난 후보 — 30일(세션 셋 이상이 썼으면 90일) 동안 쓰이지 않았거나, 과제 범위의 후보인데 그 Inbox Task 가 닫힌 지
    14일이 지났다(`closed` — 그런 Task 의 id). 전체 쇠퇴가 아직 돌지 않았어도 검색 · 꾸러미 · 합치기 · 읽기는 이 조건으로 그 후보를
    내주지 않는다(내주면 사용 시각이 오늘로 바뀌어 폐기를 피한다 — 교차 검토 1차 P1-1, 닫힌 Task 는 2차 P1-1). 닫힌 Task 는 확장 IN
    매개변수로 싣는다(두 백엔드 — PostgreSQL · SQLite — 에서 같이 돈다). `closed` 가 None 이면 어느 Inbox Task 가 닫혔는지
    모른다(Inbox 를 한 번도 못 읽었다) — 그 동안은 Inbox Task 의 후보를 내주지 않는다(3차 P2-2). `unknown` 은 파일을 읽지 못했고 이전
    값도 없는 Task 다 — 그 후보도 같은 까닭으로 내주지 않는다(5차 P2-2). 둘 다 폐기하지는 않는다(`_expiry_reason`)."""
    used = sa.func.coalesce(E.c.last_used_at, E.c.created_at)
    late = [sa.and_(E.c.support < SUPPORTED, used < now - DECAY_INFERRED),
            sa.and_(E.c.support >= SUPPORTED, used < now - DECAY_SUPPORTED)]
    if closed is None:
        late.append(sa.and_(E.c.scope == "task", E.c.task_id.like("task\\_%", escape="\\")))
    else:
        held = sorted({*closed, *unknown})
        if held:
            tasks = sa.bindparam("closed_tasks", held, expanding=True, unique=True)
            late.append(sa.and_(E.c.scope == "task", E.c.task_id.in_(tasks)))
    return sa.and_(E.c.status == "inferred", ~_has_person_confirmed_revision(), sa.or_(*late))


def _expiry_reason(row: Any, now: datetime, closed: Optional[Sequence[str]] = ()) -> Optional[str]:
    """`_expired` 의 한 행 판 — 폐기 사유(`task_closed` · `decay`) 또는 None. 닫힌 Task 를 모르면(None) 그 규칙으로는 폐기하지 않는다 —
    기한이 지났다고 증명할 수 없다."""
    if row.status != "inferred":
        return None
    if closed is not None and row.scope == "task" and row.task_id in closed:
        return "task_closed"
    used = _aware(row.last_used_at or row.created_at)
    limit = DECAY_SUPPORTED if int(row.support) >= SUPPORTED else DECAY_INFERRED
    return "decay" if now - used > limit else None


def _db_errors(fn: Callable) -> Callable:
    """DB 에 닿지 못한 실패(연결 · 드라이버 · 시간 초과)를 `MemoryUnavailable`(503)로 바꾸고 DB 를 잠시 "다운" 으로 기억한다
    (`db.note_failure`). 데이터 한 줄의 거절(무결성 · 값 오류)은 그대로 올린다 — 가용성 문제로 덮지 않는다(교차 검토 P1-5)."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except (sa.exc.DBAPIError, sa.exc.TimeoutError) as exc:
            # 연결 풀의 대기 시간 초과(`sa.exc.TimeoutError`)는 DBAPIError 가 아니다 — 같이 잡아야 500 이 아니라 503 이다(교차 검토 2차 P1-2)
            if getattr(getattr(exc, "orig", None), "sqlstate", None) in _DEADLINE_STATES:
                # 이 호출에 건 문장 · 잠금 시간 제한(`_deadline`)이 끊었다 — DB 는 살아 있으니 "다운" 으로 기억하지 않는다(인덱스가 파일 모드로
                # 내려가지 않게)
                raise MemoryUnavailable("The memory database did not answer in time") from exc
            if not db.is_connection_error(exc):
                raise
            if not memdb.team_database():
                # 로컬 SQLite 파일 — 다른 쓰기가 잠금을 오래 쥐었거나 파일을 열 수 없다. Nabla 의 인덱스 DB 와는 상관이 없다
                raise MemoryUnavailable("The memory database is busy or cannot be opened right now") from exc
            db.note_failure(exc, "memory")
            raise MemoryUnavailable("The Nabla database is not reachable right now") from exc

    return wrapper


@dataclass
class PackItem:
    entry: dict[str, Any]
    score: float


@dataclass
class Pack:
    items: list[PackItem] = field(default_factory=list)
    dropped: int = 0
    suspect: int = 0
    locked: list[dict[str, str]] = field(default_factory=list)      # 닿지만 잠긴 기억의 id 와 이름(D785) — 글은 없다
    locked_more: int = 0                                            # 이름을 싣지 못한 잠긴 기억의 수

    @property
    def ids(self) -> list[str]:
        return [i.entry["id"] for i in self.items]


class MemoryStore:
    """기억 저장소 하나. 시계와 임베딩은 주입할 수 있다 — 시험은 벽시계를 읽지 않는다(AGENTS.md)."""

    def __init__(self, *, clock: Optional[Callable[[], datetime]] = None,
                 embedder: Any = "configured", decay_every: float = DECAY_EVERY,
                 closed_tasks: Optional[Callable[[], dict[str, datetime]]] = None,
                 closed_tasks_ttl: float = CLOSED_TASKS_TTL):
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._embedder = embedder
        self._decay_every = decay_every
        self._closed_source = closed_tasks          # None 이면 부를 때마다 모듈의 `_closed_inbox_tasks` 를 찾는다(시험 봉인이 먹게)
        self._closed_ttl = closed_tasks_ttl
        self._closed_cache: tuple[float, Optional[InboxState]] = (0.0, None)
        self._closed_lock = threading.Lock()
        self._decay_at = 0.0
        self._decay_lock = threading.Lock()
        self._tables_ok_url: Optional[str] = None
        self._vectors: tuple[Optional[str], float, bool] = (None, 0.0, False)
        self._ext_version: tuple[Optional[str], bool] = (None, False)
        self._indexed: set[tuple[Optional[str], int]] = set()
        self._injected: dict[str, set[str]] = {}
        self._core_seen: dict[str, dict[str, int]] = {}
        self._injected_lock = threading.Lock()
        self._jobs_opted = False

    def note_injected(self, session_id: Optional[str], ids: Sequence[str]) -> None:
        """이 세션에 꾸러미로 실어 준 항목 id 를 기록한다 — 같은 세션이 받은 기억을 그대로 다시 쓸 때(메아리) support 를 올리지 않게."""
        if not session_id or not ids:
            return
        clean = [i for i in ids if valid_id(i)]
        if not clean:
            return
        with self._injected_lock:
            if session_id not in self._injected and len(self._injected) >= 1024:
                self._injected.pop(next(iter(self._injected)))
            self._injected.setdefault(session_id, set()).update(clean)

    def _is_injected(self, session_id: Optional[str], mid: str) -> bool:
        if not session_id:
            return False
        with self._injected_lock:
            return mid in self._injected.get(session_id, ())

    def core_seen(self, session_id: Optional[str]) -> dict[str, int]:
        """이 세션에 보낸 core 블록의 판(D546). Chat 은 차례마다 새 러너라 러너에 두면 매 차례 다시 간다. 서버를 다시 띄우면 비고, 그러면 한 번 더 보낼 뿐이다."""
        with self._injected_lock:
            return dict(self._core_seen.get(session_id or "", {}))

    def note_core_sent(self, session_id: Optional[str], blocks: Sequence[Mapping[str, Any]], *, fresh: bool = False) -> None:
        """실제로 보낸 판을 적는다. `fresh` 는 새 벤더 세션이다 — 앞 세션이 받은 판은 이 세션과 상관없다."""
        if not session_id:
            return
        with self._injected_lock:
            if fresh:
                self._core_seen.pop(session_id, None)
            if not blocks:
                return
            if session_id not in self._core_seen and len(self._core_seen) >= 1024:
                self._core_seen.pop(next(iter(self._core_seen)))
            self._core_seen.setdefault(session_id, {}).update({b["id"]: b["version"] for b in blocks})

    # ── 준비 ────────────────────────────────────────────────────────
    def now(self) -> datetime:
        return _aware(self._clock())

    def selection(self) -> embeddings.Selection:
        """지금의 임베딩 제공자 — 설정(env) 또는 주입한 임베딩(시험 · 벤치). 주입한 None 은 `none` 과 같다."""
        if self._embedder == "configured":
            return embeddings.selection()
        emb = self._embedder
        if emb is None:
            return embeddings.Selection(embeddings.NONE, reason=f"semantic search is off ({embeddings.TURN_ON})")
        return embeddings.Selection(str(getattr(emb, "provider", "injected")), getattr(emb, "model", None), embedder=emb)

    def embedder(self) -> Optional[embeddings.Embedder]:
        return self.selection().embedder

    def closed_tasks(self) -> Optional[InboxState]:
        """Inbox 에서 읽은 것(`InboxState`). `CLOSED_TASKS_TTL` 동안 기억한다. 폴더를 못 읽으면 마지막으로 읽은 것을 그대로 쓴다 — 실패를 빈
        표로 덮으면 이미 알던 종료 시각이 사라져 기한이 지난 후보가 되살아난다(교차 검토 3차 P2-2). 파일 하나를 못 읽으면 그 Task 는 마지막
        종료 시각을 쓰고(4차 P2-3), 이전 값도 없으면 `unknown` 이다 — 열린 Task 로 보지 않는다(5차 P2-2). 한 번도 읽지 못했으면 None(모름).
        공급자는 닫힌 표 하나, 또는 (닫힌 표, 읽지 못한 id) 를 돌려준다."""
        with self._closed_lock:
            at, cached = self._closed_cache
            if at and time.monotonic() - at < self._closed_ttl:
                return cached
        try:
            got = (self._closed_source or _closed_inbox_tasks)()
            closed, unreadable = got if isinstance(got, tuple) else (got, set())
            merged = dict(closed or {})
            unknown: set[str] = set()
            if unreadable:
                with self._closed_lock:
                    previous = self._closed_cache[1]
                for task in unreadable:
                    if task in merged:
                        continue
                    if previous is not None and task in previous.closed:
                        merged[task] = previous.closed[task]
                    else:
                        unknown.add(task)
            fresh: Optional[InboxState] = InboxState(merged, frozenset(unknown))
        except Exception as exc:  # noqa: BLE001 — Inbox 를 못 읽어도 기억은 돈다
            _log.warning("memory: the Inbox could not be read (%s); keeping the last known closed tasks", type(exc).__name__)
            with self._closed_lock:
                fresh = self._closed_cache[1]
        with self._closed_lock:
            self._closed_cache = (time.monotonic(), fresh)
        return fresh

    def _inbox_view(self, now: datetime) -> Optional[tuple[list[str], list[str]]]:
        """(닫힌 지 14일이 지난 Inbox Task 의 id, 열렸는지 모르는 Task 의 id) — 두 쪽 모두 그 과제 범위의 후보를 내주지 않는다. Inbox 를
        한 번도 못 읽었으면 None(모든 Inbox Task 를 모른다)."""
        state = self.closed_tasks()
        if state is None:
            return None
        closed = sorted(t for t, at in state.closed.items() if _aware(at) < now - DECAY_TASK_CLOSED)
        return closed, sorted(state.unknown)

    def _expired_clause(self, now: datetime) -> sa.ColumnElement:
        view = self._inbox_view(now)
        return _expired(now, None) if view is None else _expired(now, view[0], view[1])

    @staticmethod
    def _deadline(c: sa.Connection, bound: Optional[float]) -> None:
        """이 트랜잭션의 문장 · 잠금 대기에 상한을 건다(`SET LOCAL` — 트랜잭션이 끝나면 풀린다, 풀의 다른 사용자에게 번지지 않는다). 러너가
        기억을 기다리다 포기해도 DB 쪽 작업이 그 연결을 오래 쥐지 않게 한다(교차 검토 3차 P1-1)."""
        if bound and c.dialect.name == "postgresql":
            ms = max(1, int(bound * 1000))
            c.execute(sa.text(f"SET LOCAL statement_timeout = {ms}"))
            c.execute(sa.text(f"SET LOCAL lock_timeout = {ms}"))

    @_db_errors
    def engine(self, bound: Optional[float] = None) -> sa.Engine:
        """기억의 엔진(`database.engine`) — Nabla 의 PostgreSQL(Team · 클라우드 등급) 또는 데이터 뿌리의 SQLite 파일(기본)."""
        if memdb.team_database():
            why = db.refusal()
            if why:
                raise MemoryUnavailable(why)
            if not db.reachable():
                raise MemoryUnavailable("The Nabla database is not reachable right now")
            eng = memdb.engine()
        else:
            try:
                eng = memdb.engine()            # 처음 부를 때 파일을 만들고 마이그레이션한다
            except (sa.exc.DBAPIError, MemoryUnavailable):
                raise
            except Exception as exc:  # noqa: BLE001 — 마이그레이션 · 디스크의 어떤 실패도 기억만 끈다(run 은 돈다)
                _log.warning("memory: the local database could not be opened (%s)", type(exc).__name__)
                raise MemoryUnavailable("The local memory database could not be opened") from exc
        key = str(eng.url)
        if self._tables_ok_url != key:
            with eng.connect() as c:
                self._deadline(c, bound)
                inspector = sa.inspect(c)
                if not inspector.has_table("memory_entries"):
                    raise MemoryUnavailable("The memory tables are missing — run `nabla db upgrade`")
                if not inspector.has_table("memory_revisions"):
                    # 새 코드 · 옛 스키마 — 서버 기동이 올리지 못한 PostgreSQL(이미 다른 workspace 에 묶인 인덱스 등). 행은 그대로 있다. 옛 칸으로 읽다 깨지지 않고 까닭을 말한다
                    raise MemoryUnavailable("The memory tables need an upgrade — run `nabla db upgrade`")
            self._tables_ok_url = key
        return eng

    def vectors_ready(self, conn: sa.Connection) -> bool:
        """이 DB 에 임베딩 표가 있는가 — PostgreSQL 은 pgvector 가 있고 제공자를 고른 설치, SQLite 는 늘(평범한 표). 1분 기억한다 — 다음
        기동의 `ensure_memory_vectors` 가 표를 만들 수 있다."""
        url, at, ok = self._vectors
        key = str(conn.engine.url)
        if url == key and time.monotonic() - at < 60:
            return ok
        ok = sa.inspect(conn).has_table("memory_vectors")
        self._vectors = (key, time.monotonic(), ok)
        return ok

    def status(self) -> dict[str, Any]:
        """상태 라우트 — 저장소 · 의미 검색 · 범위가 지금 어떤가. 실패도 문장으로 돌려준다(던지지 않는다)."""
        out = self._status()
        # 저장소 칸은 엔진을 열어 본 **뒤에** 잰다(D470) — SQLite 파일은 `engine()` 이 처음 만들므로, 앞에서 재면 첫 호출이 "아직 없다" 를
        # 말하고 바로 다음 호출은 "있다" 를 말한다. 열지 못한 경우(`reason` 이 있다)에는 없는 그대로 나간다
        out["storage"] = memdb.describe()
        return out

    def _status(self) -> dict[str, Any]:
        sel = self.selection()
        settings = memory_settings.load()
        out: dict[str, Any] = {"available": False, "semantic": None, "scopes": policy.scope_states(),
                               "embeddings": sel.describe(),
                               "tiers": {tier: settings[tier] for tier in memory_settings.TIERS},
                               "budget_limits": dict(settings["budget"]), "settings_generation": settings["generation"]}
        try:
            eng = self.engine()
            with eng.connect() as c:
                vectors = self.vectors_ready(c)
                out["entries"] = int(c.execute(sa.select(sa.func.count()).select_from(E)).scalar() or 0)
                now = self.now()
                if vectors and sel.embedder is not None:
                    # 아직 벡터가 없는 항목 — 제공자를 막 켰거나 끝점이 쓰기 때 답하지 않았다. 서버가 뒤에서 채운다(`backfill`)
                    fingerprint = embeddings.fingerprint(sel)
                    out["vectors_pending"] = int(c.execute(sa.select(sa.func.count()).select_from(_VIEW).where(
                        *jobs.eligible(fingerprint, sel.embedder.model, now), jobs.not_held(fingerprint))).scalar() or 0)
                queue = jobs.queue_status(c)
                out["queue"] = {**queue, "oldest_at": _iso(queue["oldest_at"])}
                out["budget"] = budget_book.today(c, now)
        except MemoryUnavailable as exc:
            out["reason"] = str(exc)
            return out
        except (sa.exc.DBAPIError, sa.exc.TimeoutError) as exc:
            if not memdb.team_database():
                # 로컬 SQLite 파일의 실패는 Nabla 의 인덱스 DB 와 상관이 없다 — 인덱스를 "다운" 으로 적지 않는다(교차 검토 12차 P3-2)
                out["reason"] = "The memory database is busy or cannot be opened right now"
                return out
            db.note_failure(exc, "memory status")
            out["reason"] = "The Nabla database is not reachable right now"
            return out
        out["available"] = True
        out["semantic"] = "ready" if (vectors and sel.embedder is not None) else self._semantic_reason(vectors, sel)
        return out

    @staticmethod
    def _semantic_reason(vectors: bool, sel: embeddings.Selection) -> str:
        """의미 검색이 꺼진 까닭 — 제공자가 먼저다(기본 `none` 이면 pgvector 가 없어도 꺼짐의 까닭은 제공자다)."""
        if sel.embedder is None:
            return sel.reason or f"semantic search is off ({embeddings.TURN_ON})"
        return PGVECTOR_MISSING if not vectors else "ready"

    def _embed(self, text: str) -> Optional[list[float]]:
        """검색어의 임베딩 하나 — 실패하면 None(키워드로 떨어진다). 돈이 나가는 끝점이면 사람이 기다리는 질의의 몫에서 먼저 예산을 잡는다(PRD §10). 가격을 모르거나 예산이 모자라면 부르지 않는다. 답이 없던 호출은 0 으로 치지 않는다."""
        sel = self.selection()
        emb = sel.embedder
        if emb is None:
            return None
        reservation = None
        cost = 0
        if not embeddings.is_local(sel):
            now = self.now()
            cost = jobs._quote(sel, text, 1, now)
            if cost is None:
                return None
            limits = memory_settings.load()["budget"]
            with memdb.writing(self.engine()).begin() as c:
                reservation = budget_book.reserve(c, amount=cost, now=now, daily_usd=limits["daily_usd"], job_usd=limits["job_usd"], interactive=True)
            if reservation is None:
                return None
        answered = False
        try:
            vec = emb.embed([text])[0]
            answered = True
        except Exception as exc:  # noqa: BLE001 — 임베딩은 선택이다. 끝점의 어떤 실패도 검색을 막지 않는다
            _log.warning("memory embedding skipped: %s", exc if isinstance(exc, embeddings.EmbeddingError)
                         else type(exc).__name__)
            return None
        finally:
            if reservation is not None:
                with memdb.writing(self.engine()).begin() as c:
                    budget_book.settle(c, reservation, cost=cost if answered else None, now=self.now())
        return vec if embeddings.valid_vector(vec) else None

    # ── 쓰기 ────────────────────────────────────────────────────────
    def _write_in_tx(self, c: sa.Connection, caller: Caller, req: WriteRequest, *, pol: Any, keys: dict[str, Any],
                     status: str, digest: str, target: Optional[tuple[str, str]], prov: dict[str, Any],
                     expired: sa.ColumnElement, now: datetime,
                     share_task: Optional[str] = None,
                     merge_confirmed: bool = True,
                     exact_match_only: bool = False,
                     lock_name: Optional[str] = None) -> tuple[dict[str, Any], Optional[str], bool]:
        """쓰기 트랜잭션 안의 본문 — `(result, embed_job, replayed)`. `write` 와 `curator.apply` 가 같은 길을 쓴다. `lock_name` 이면 쓴 것을 같은 트랜잭션에서
        잠근다(D785) — 저장과 잠금 사이에 에이전트가 읽는 틈이 없다. 합쳐졌으면 합쳐진 항목이 잠긴다: 같은 글이 열린 채 남지 않는다."""
        if c.dialect.name == "postgresql":
            lock = (f"{req.scope}|{keys.get('owner_id') or ''}|{keys.get('task_id') or ''}|"
                    f"{keys.get('owner_agent_id') or ''}|{keys.get('workspace_id') or ''}|"
                    f"{keys.get('org_id') or ''}|{req.kind}")
            c.execute(sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": lock})
        request_target = {**keys, "share_to_task_id": share_task} if share_task else keys
        if lock_name is not None:
            request_target = {**request_target, "lock_name": lock_name}     # 잠그지 않은 첫 쓰기의 답을 잠근 것으로 돌려주지 않는다
        if req.replaces is not None:
            request_target = {**request_target, "replaces": req.replaces}
        requested_task = req.task_id or caller.primary_task
        legacy_target = ({**keys, "task_id": requested_task}
                         if req.scope == "task" and requested_task and requested_task != keys.get("task_id") else None)
        answered = self._prior_answer(c, caller, req, request_target, legacy_target=legacy_target)
        if answered is not None:
            # 지금 읽을 수 있는 동안만 처음 답이다(교체의 재전송과 같다) — 그 사이 잊힌 기억의 id 를 성공으로 돌려주지 않고 되살리지도 않는다
            pol.require_read(caller, self._row(c, answered["id"]))
            self._require_shared_replay(c, caller, answered)
            return answered, None, True
        locks.refuse_copy(c, caller, " ".join((req.body, *req.tags)))
        superseded = self._check_replaces(c, caller, req.replaces) if req.replaces is not None else None
        # 날짜를 준 쓰기는 합치지 않는다 — 다른 구간의 주장이다
        found = (
            None if req.valid_from or req.valid_to
            else self._duplicate(
                c, caller, req, keys, digest, expired, now,
                include_confirmed=merge_confirmed, exact_match_only=exact_match_only, exclude_id=req.replaces,
            )
        )
        if found is not None:
            result = self._merge(c, caller, found, req, digest, prov, now)
        else:
            self._check_connection_room(c, caller)
            result = self._insert(c, req, keys, status, digest, prov, now)
        if superseded is not None:
            from backend.memory import graph as memory_graph

            if result["id"] == superseded.id:
                raise MemoryInvalid("A memory cannot supersede itself")
            link_doc = memory_graph._link_in_tx(c, caller, result["id"], superseded.id, "supersedes", now)
            self._retire(c, superseded, now, "superseded", operation="supersede", actor=prov)
            result["replaces"] = superseded.id
            result["supersedes_link"] = link_doc
        job = self._enqueue_embedding(c, result, target, digest, now)
        self._attach_share(c, caller, result, share_task, now=now, expired=expired)
        if lock_name is not None:
            locks.lock_in_tx(c, self, caller, self._row(c, result["id"], lock=True), lock_name, now)
            result["locked"] = True
        self._remember_answer(c, caller, req, result, now, request_target)
        return result, job, False

    @_db_errors
    def write(self, caller: Caller, req: WriteRequest, *, share_to_task_id: Any = None,
              merge_confirmed: bool = True, exact_match_only: bool = False, lock_name: Any = None) -> dict[str, Any]:
        _check_writable(caller)
        lock = locks.checked(caller, lock_name) if lock_name is not None else None
        # 표면(REST · MCP)이 이미 검사했어도 여기서 다시 잰다 — 러너 · 가져오기 같은 안쪽 호출도 같은 규칙을 지난다
        req = checked_request(req)
        if (req.valid_from or req.valid_to or req.temporal_mode == "explicit") and not memory_settings.enabled("temporal"):
            raise TierOff(TEMPORAL_OFF)
        share_task = check_task_id(share_to_task_id, required=True) if share_to_task_id is not None else None
        if req.operation == "replace":
            if lock is not None:
                raise MemoryInvalid("Lock a memory you already saved from its own card")
            return self._write_replace(caller, req, share_task=share_task)
        req = policy.with_default_scope(caller, req)
        if share_task and req.scope != "agent":
            raise MemoryInvalid("Only agent memories can be shared to a task")
        eng = self.engine()
        pol = policy.policy(req.scope)
        keys = pol.write_columns(caller, req)
        status = policy.write_status(caller)
        self.maybe_decay()
        digest = body_hash(req.body)
        now = self.now()
        # 공유 범위의 본문은 주인이 고른 임베딩 끝점으로 보내지 않는다(Phase 2 PRD §11-4) — 팀의 제공자 · 지불 계정을 정하는 설정이 들어올 때까지 키워드로만 찾는다.
        # Workspace 에 든 세션이 과제 범위로 쓴 본문도 그렇다 — 범위가 아니라 이 쓰기의 자리 칸(`keys`)으로 잰다(D598)
        target = self._embedding_target(req.scope, keys, caller)
        prov = self._provenance(caller, keys.get("task_id"), now)
        # 만료 조건(닫힌 Inbox Task 를 읽을 수 있다 — 파일 I/O)은 잠금 · 트랜잭션 전에 짓는다 — 같은 파티션의 쓰기를 그 동안 붙잡지 않게
        # (교차 검토 Kimi P3-5)
        expired = self._expired_clause(now)
        with memdb.writing(eng).begin() as c:
            result, job, replayed = self._write_in_tx(
                c, caller, req, pol=pol, keys=keys, status=status, digest=digest,
                target=target, prov=prov, expired=expired, now=now, share_task=share_task,
                merge_confirmed=merge_confirmed, exact_match_only=exact_match_only, lock_name=lock,
            )
            if replayed:
                return result
        self._embed_after_commit(job)
        self._finish_attached_share(caller, result)
        self._audit("memory_saved", caller, result, summary=f"Memory {'merged' if result['merged'] else 'saved'} "
                    f"({req.scope}, {result['status']})")
        if result.get("supersedes_link"):
            from backend.memory import graph as memory_graph

            memory_graph._audit("memory_linked", caller, result["supersedes_link"], summary="Memories linked (supersedes)")
        if lock is not None:
            self._audit("memory_locked", caller, result, summary=f"Memory locked ({req.scope})")
        return {k: v for k, v in result.items() if not k.startswith("_")}

    @staticmethod
    def _check_connection_room(c: sa.Connection, caller: Caller) -> None:
        """바깥 연결 하나가 저장소를 혼자 채우지 못하게 한다(D550) - 속도 제한만으로는 하루 수만 행이 쌓여 같은 설치의 모두가 느려지고 디스크가 찬다. 합치기 · 교체는 새 행이 아니라 재지 않는다.
        폐기 · 지운 행은 세지 않는다(쇠퇴가 후보를 치우면 자리가 다시 난다). 사람과 Nabla 가 띄운 에이전트는 연결이 없어 재지 않는다."""
        if not caller.connection:
            return
        live = c.execute(sa.select(sa.func.count()).select_from(E).where(E.c.connection == caller.connection, E.c.status != "retired",
                                                                         E.c.purged_at.is_(None))).scalar()
        if int(live or 0) >= CONNECTION_ENTRIES_MAX:
            raise MemoryQuotaExceeded(f"This connection already keeps {CONNECTION_ENTRIES_MAX:,} memories. Unconfirmed memories expire over time, so try again later or ask a person")

    # ── 교체 ────────────────────────────────────────────────────────
    def _write_replace(self, caller: Caller, req: WriteRequest, *, share_task: Optional[str] = None) -> dict[str, Any]:
        """본문을 바꾼다(PRD §7) — 행을 고치지 않고 판을 더한다. `change`(기본)는 저장한 때부터의 변경이라 그 전의 사실은 그대로이고 미래 예약 앞에서 멈춘다. `explicit` 는 사람이 준 구간의 교정 · 예약이다(`valid_from` 필수, temporal 이 켜져 있어야 한다).
        사람 또는 자기 후보만 — 지우기와 같은 권리다. `expected_version` 이 지금 판이 아니면 409 와 `current_version` 이다. 사람이 쓰면 확정, 에이전트가 자기 후보를 고치면 후보다."""
        eng = self.engine()
        now = self.now()
        expired = self._expired_clause(now) if share_task else None
        share_at = now
        request_target = {"share_to_task_id": share_task} if share_task else None
        job = None
        digest = body_hash(req.body)
        prov_time = now
        target: Optional[tuple[str, str]] = None
        with memdb.writing(eng).begin() as c:
            head = self._row(c, req.memory_id, lock=True)
            pol = policy.policy(head.scope)
            pol.require_read(caller, head)
            if req.owner_agent_id is not None and (head.scope != "agent" or head.owner_agent_id != req.owner_agent_id):
                raise MemoryNotFound("No memory with that id")
            # 재전송은 처음 답이다 — 그 사이 사람이 확정하거나 폐기했어도 이미 끝난 쓰기이고 새로 쓰지 않는다(D545). 읽을 수 있는지만 먼저 잰다
            if share_task and head.scope != "agent":
                raise MemoryInvalid("Only agent memories can be shared to a task")
            answered = self._prior_answer(c, caller, req, request_target)
            if answered is not None:
                self._require_shared_replay(c, caller, answered)
                return answered
            if not self._may_change(c, pol, caller, head):
                raise MemoryDenied(pol.change_refusal(caller))
            if head.purged_at is not None or head.status == "retired":
                raise MemoryInvalid("A retired memory cannot be replaced. Restore it first")
            if policy.locked(head):
                raise MemoryInvalid(locks.UNLOCK_FIRST)               # 새 판의 글이 열린 행에 남는다(D785)
            locks.refuse_copy(c, caller, " ".join((req.body, *req.tags)))
            target = self._embedding_target(head.scope, {"workspace_id": head.workspace_id, "org_id": head.org_id}, caller)
            if int(head.version) != req.expected_version:
                raise MemoryConflict("This memory has changed since you read it. Read it again", current_version=int(head.version))
            shown = revisions.visible(c, head.id, now)
            base = shown if shown is not None else c.execute(sa.select(R).where(R.c.revision_id == head.latest_revision_id)).first()
            unchanged = req.temporal_mode != "explicit" and shown is not None and shown.body_hash == digest and not ({"tags", "importance", "category"} & req.given)
            if unchanged:
                cat = category_of(shown.tags)
                result = {"id": head.id, "scope": head.scope, "status": head.status, "merged": False, "changed": False, "support": int(head.support),
                          "task_id": head.task_id, "version": int(head.version), "revision_id": shown.revision_id,
                          **({"category": cat} if cat else {}),
                          **_agent_key(head.owner_agent_id), **_team_keys(head.workspace_id, head.org_id)}
            else:
                prov = self._provenance(caller, head.task_id, prov_time)
                at = revisions.commit_time(c, head.id, now)
                version = int(head.version) + 1
                status = policy.write_status(caller)
                base_tags = list(base.tags or [])
                if "tags" in req.given:
                    if "category" in req.given:
                        next_tags = list(req.tags)
                    else:
                        kept_cat = next((t for t in base_tags if t in CATEGORY_TAGS), None)
                        has_cat = any(t in CATEGORY_TAGS for t in req.tags)
                        next_tags = [*req.tags, kept_cat] if kept_cat and not has_cat and len(req.tags) < TAGS_MAX else list(req.tags)
                elif "category" in req.given:
                    next_tags = merge_category_tag([t for t in base_tags if t not in CATEGORY_TAGS], req.category)
                else:
                    next_tags = base_tags
                values = {"body": req.body, "body_hash": digest, "status": status, "tags": next_tags,
                          "importance": req.importance if "importance" in req.given else float(base.importance)}
                if req.temporal_mode == "explicit":
                    start, end, origin = req.valid_from, req.valid_to, "explicit"
                else:
                    start, end, origin = at, revisions.next_boundary(c, head.id, at), "write_time"
                    share_at = at
                revision = revisions.splice(c, head.id, start=start, end=end, version=version, values=values, recorded_at=at, origin=origin, operation="replace", actor=prov)
                revisions.project(c, head.id, now, revision, version=version, updated_at=now, last_used_at=now)
                c.execute(sa.insert(S).values(memory_id=head.id, **prov))
                cat = category_of(next_tags)
                result = {"id": head.id, "scope": head.scope, "status": status, "merged": False, "changed": True, "support": int(head.support), "task_id": head.task_id,
                          "version": version, "revision_id": revision, "_revision": revision,
                          **({"category": cat} if cat else {}),
                          **_agent_key(head.owner_agent_id), **_team_keys(head.workspace_id, head.org_id)}
                job = self._enqueue_embedding(c, result, target, digest, now)
            self._attach_share(c, caller, result, share_task, now=now, expired=expired, source_at=share_at)
            self._remember_answer(c, caller, req, result, now, request_target)
        self._embed_after_commit(job)
        self._finish_attached_share(caller, result)
        if unchanged:
            return result
        self._audit("memory_replaced", caller, result, summary=f"Memory replaced ({head.scope}, {status})")
        return {k: v for k, v in result.items() if not k.startswith("_")}

    @staticmethod
    def _confirmed_by_person(c: sa.Connection, memory_id: str) -> bool:
        return c.execute(sa.select(R.c.revision_id).where(R.c.memory_id == memory_id, R.c.invalidated_at.is_(None), R.c.status == "confirmed").limit(1)).first() is not None

    @staticmethod
    def _confirmed_by_person_many(c: sa.Connection, memory_ids: Iterable[str]) -> set[str]:
        """`_confirmed_by_person` 의 여러 항목 판 — 그 가운데 사람이 확정한 판이 살아 있는 항목의 id. 항목마다 묻지 않고 묶음(`revisions.MANY`)마다 한 문장이다."""
        ids = list(dict.fromkeys(memory_ids))
        out: set[str] = set()
        for start in range(0, len(ids), revisions.MANY):
            out.update(c.execute(sa.select(R.c.memory_id).where(R.c.memory_id.in_(ids[start:start + revisions.MANY]), R.c.invalidated_at.is_(None),
                                                                R.c.status == "confirmed").distinct()).scalars())
        return out

    @staticmethod
    def _not_confirmed_since(c: sa.Connection, heads: Sequence[Any]) -> list[Any]:
        """잠근 머리 가운데 사람이 확정한 판이 없는 것 — 잠근 **뒤에** 새 문장으로 잰다. 잠금을 기다린 문장의 EXISTS 는 문장을 시작할 때의 것이라(Read Committed 는 잠근 표만 다시 읽는다) 그사이 커밋된 사람의 예약 확정을 보지 못한다."""
        if not heads:
            return []
        confirmed = {r[0] for r in c.execute(sa.select(R.c.memory_id).where(R.c.memory_id.in_([h.id for h in heads]), R.c.invalidated_at.is_(None), R.c.status == "confirmed"))}
        return [h for h in heads if h.id not in confirmed]

    def _may_change(self, c: sa.Connection, pol: Any, caller: Caller, head: Any) -> bool:
        """교체 · 지우기의 권리(D545) — 에이전트는 사람이 확정한 판이 하나라도 살아 있는 항목을 고치지 못한다. 아직 발효되지 않은 예약도 사람이 손댄 것이다. 머리가 잠긴 뒤에 부른다."""
        if caller.is_agent and self._confirmed_by_person(c, head.id):
            return False
        return pol.can_forget(caller, head)

    def _may_supersede(self, c: sa.Connection, pol: Any, caller: Caller, head: Any) -> bool:
        """대체(`replaces`)의 권리 — 지금의 쓰기 · 수정 권한(`_may_change`)을 그대로 지난다.
        Chat 엔진의 에이전트들(`caller.at_home`)은 연결 하나를 나눠 쓰므로 연결이 같다는 것만으로는 남의 후보를 대신할 수 없다."""
        if not self._may_change(c, pol, caller, head):
            return False
        if caller.is_agent and caller.at_home:
            same_owner_agent = (head.scope == "agent" and caller.canonical_agent_id is not None
                                and head.owner_agent_id == caller.canonical_agent_id)
            if not same_owner_agent and head.by_agent != caller.agent_id:
                return False
        return True

    def _check_replaces(self, c: sa.Connection, caller: Caller, replaces_id: str) -> sa.Row:
        """대체할 옛 기억을 잠그고 권한과 상태를 잰다 — 남의 기억 · 사람이 확정한 기억 · 잠근 기억 · 폐기/지운 기억은 거절한다."""
        old = self._row(c, replaces_id, lock=True)
        old_pol = policy.policy(old.scope)
        old_pol.require_read(caller, old)
        if not self._may_supersede(c, old_pol, caller, old):
            raise MemoryDenied(old_pol.change_refusal(caller))
        if policy.locked(old):
            raise MemoryInvalid(locks.UNLOCK_FIRST)
        if old.purged_at is not None:
            raise MemoryInvalid("A forgotten memory cannot be superseded")
        if old.status == "retired":
            raise MemoryInvalid("A retired memory cannot be superseded")
        return old

    # ── 멱등 키 ─────────────────────────────────────────────────────
    @staticmethod
    def _writer_key(caller: Caller) -> str:
        """멱등 키가 묶이는 쓴 쪽 — 서버가 정한 자격에서 낸다. 호출자가 고를 수 없다.
        기존 범위(`personal` · `task` · `workspace` · `org`)의 멱등 키와 바이트 단위 호환을 유지하기 위해 4칸 형식을 보존한다."""
        return "|".join((caller.kind, caller.owner_id or "", caller.agent_id or "", caller.connection or ""))[:255]

    @staticmethod
    def _payload_hash(req: WriteRequest, target: Optional[dict[str, Any]] = None) -> str:
        fields = {name: getattr(req, name) for name in ("operation", "scope", "body", "kind", "tags", "importance", "task_id",
                                                        "workspace_id", "org_id", "memory_id", "expected_version", "temporal_mode")}
        if req.owner_agent_id is not None:
            fields["owner_agent_id"] = req.owner_agent_id
        if req.category is not None:
            fields["category"] = req.category
        if req.replaces is not None:
            fields["replaces"] = req.replaces
        # 준 것과 주지 않은 것은 다른 요청이다 — 교체는 주지 않은 꼬리표 · 중요도를 이어받는다. 날짜는 시간축의 정밀도로 잰다
        # 서버가 푼 열쇠(`target`)도 내용이다 — 열쇠를 생략한 쓰기는 지금의 소속 · 묶인 과제로 풀리므로, 옮긴 뒤의 재전송은 같은 요청이 아니고 옛 자리의 답을 받지 못한다
        given_keys = {"tags", "importance", *({"category"} if "category" in req.given else ())}
        fields.update(valid_from=_iso_exact(req.valid_from), valid_to=_iso_exact(req.valid_to), given=sorted(req.given & given_keys), target=target or {})
        return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

    def _prior_answer(self, c: sa.Connection, caller: Caller, req: WriteRequest, target: Optional[dict[str, Any]] = None,
                      *, legacy_target: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
        if not req.request_id:
            return None
        legacy_hash = self._payload_hash(req, legacy_target) if legacy_target is not None else None
        return self._prior_raw(c, caller, req.request_id, self._payload_hash(req, target), legacy_hash=legacy_hash)

    def _remember_answer(self, c: sa.Connection, caller: Caller, req: WriteRequest, result: dict[str, Any], now: datetime, target: Optional[dict[str, Any]] = None) -> None:
        if req.request_id:
            self._remember_raw(c, caller, req.request_id, self._payload_hash(req, target), req.operation, result, now)

    def _prior_raw(self, c: sa.Connection, caller: Caller, request_id: Optional[str], payload_hash: str,
                   *, legacy_hash: Optional[str] = None) -> Optional[dict[str, Any]]:
        """같은 쓴 쪽 · 같은 키 · 같은 내용은 처음 답을 돌려준다 — 재전송이 두 번 쓰지 않는다. 같은 키에 다른 내용은 409 다(PRD §8)."""
        if not request_id:
            return None
        writer = self._writer_key(caller)
        if c.dialect.name == "postgresql":
            c.execute(sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"request|{writer}|{request_id}"})
        prior = c.execute(sa.select(Q).where(Q.c.writer_key == writer, Q.c.request_id == request_id)).first()
        if prior is None:
            return None
        if prior.payload_hash not in (payload_hash, legacy_hash):
            raise MemoryConflict("That request_id was already used with different content")
        return dict(prior.response)

    def _remember_raw(self, c: sa.Connection, caller: Caller, request_id: Optional[str], payload_hash: str, operation: str, result: dict[str, Any], now: datetime) -> None:
        if request_id:
            c.execute(sa.insert(Q).values(writer_key=self._writer_key(caller), request_id=request_id, operation=operation, payload_hash=payload_hash,
                                          response={k: v for k, v in result.items() if not k.startswith("_")}, created_at=now))

    def _embedding_target(self, scope: str, place: dict[str, Any], caller: Caller) -> Optional[tuple[str, str]]:
        """이 쓰기의 임베딩 대상 (모델, 지문) — 트랜잭션 전에 잰다(설정 파일을 읽는다). 고르지 않았거나, 공유 범위거나, Workspace · 조직의 자리(`place` 의
        `workspace_id` · `org_id`)에 쓰면 None — 작업 큐의 `jobs.owner_place` 와 같은 규칙이다(D598). 공유 세션 · 봇 대화의 차례가 쓴 본문도 None 이다(D599,
        `jobs.chat_sendable` — 그 대화를 못 읽거나 아직 문서가 없으면 지금은 보내지 않고 채우기가 다시 잰다). 기본 설치는 여기서 끝이다(모델 호출 0)."""
        if scope not in CORE_SCOPES or not jobs.sendable_place(place.get("workspace_id"), place.get("org_id")):
            return None
        sel = self.selection()
        if sel.embedder is None or not jobs.chat_sendable(caller.session_id):
            return None
        return (sel.model or "", embeddings.fingerprint(sel))

    @staticmethod
    def _keyword_only(caller: Caller) -> bool:
        """이 호출자의 검색어 · 세션 시작 질의를 주인의 임베딩 끝점으로 보내지 않는가(D599) — 동료(사람), Workspace 에 든 세션, 자리를 모르는 세션(명부를 못 읽음),
        그리고 주인만 읽는 대화가 아닌 Chat 차례(`jobs.chat_sendable` — 공유 세션 · 봇 대화 · 문서를 못 읽거나 없는 대화). 그런 호출자는 키워드로만 찾는다.
        문서가 없는 대화도 닫는 쪽이다: 도는 공유 대화의 문서가 지워지거나 정리돼도 그 차례가 주인의 것으로 풀리지 않는다(교차 리뷰 2회차 P2). 대신 화면이
        문서를 저장하기 전인 새 대화의 첫 차례는 키워드 · 최근순으로 고른다."""
        if caller.is_member:
            return True
        try:
            if policy.session_workspace(caller) is not None:
                return True
        except MemoryUnavailable:
            return True
        session = caller.session_id or ""
        return caller.is_agent and session.startswith("chat:") and not jobs.chat_sendable(session)

    def _enqueue_embedding(self, c: sa.Connection, result: dict[str, Any], target: Optional[tuple[str, str]], digest: str, now: datetime) -> Optional[str]:
        """원문과 같은 트랜잭션에서 작업을 낸다(outbox, PRD §5.2) — 이미 그 본문의 벡터가 있으면 내지 않는다(꼬리표만 바뀐 새 판을 다시 임베딩하지 않는다). 메아리로 거른 쓰기는 대상이 아니다."""
        revision_id = result.get("_revision")
        if target is None or not revision_id or not self.vectors_ready(c):
            return None
        model, fingerprint = target
        if c.execute(sa.select(V.c.memory_id).where(V.c.memory_id == result["id"], V.c.model == model, V.c.body_hash == digest,
                                                    sa.or_(V.c.fingerprint == fingerprint, V.c.fingerprint.is_(None)))).first() is not None:
            return None
        return jobs.enqueue_embedding(c, memory_id=result["id"], revision_id=revision_id, fingerprint=fingerprint, now=now)

    def _embed_after_commit(self, job: Optional[str]) -> None:
        """방금 낸 작업을 바로 돌려 본다 — 끝점이 살아 있으면 쓴 사실이 곧바로 의미 검색에 잡힌다. 원문은 이미 커밋됐고 실패는 쓰기의 실패가 아니다(작업이 남아 뒤에 다시 돈다). 끝점을 기다리는 동안 연결을 쥐지 않는다."""
        if job is None:
            return
        try:
            jobs.run_once(self, limit=1, only=[job])
        except Exception as exc:  # noqa: BLE001 — 임베딩은 선택이다. 어떤 실패도 쓰기를 막지 않는다
            _log.warning("memory embedding deferred: %s", type(exc).__name__)

    def _provenance(self, caller: Caller, task_id: Optional[str], now: datetime) -> dict[str, Any]:
        """출처 — 서버가 찍는다(#37 §8.3). 과제 칸은 그 쓰기가 일어난 과제(과제 범위면 열쇠, 아니면 호출자가 주로 삼는 과제)."""
        task = task_id or caller.primary_task
        return {"origin": caller.origin, "by_agent": caller.agent_id if caller.is_agent else None,
                "by_user": caller.owner_id, "connection": caller.connection, "task_id": task,
                "session_id": caller.session_id, "run_id": caller.run_id, "created_at": now}

    @staticmethod
    def _same_key(req: WriteRequest, keys: dict[str, Any], now: datetime) -> list[sa.ColumnElement]:
        """합칠 수 있는 지금의 판 — 같은 (범위, 열쇠, 종류)의 살아 있는 항목에서 지금 유효한 판과만 잰다. 옛 본문과 같다고 합치지 않는다(PRD §5.1 "동일 원문 병합 범위"). 잠근 기억과도
        견주지 않는다(D785) — 합쳐졌다는 답이 잠근 글을 짐작해 맞혀 보는 길이 된다."""
        out = [E.c.scope == req.scope, E.c.kind == req.kind, E.c.status != "retired", E.c.purged_at.is_(None), E.c.locked_at.is_(None), revisions.current(now)]
        for col in ("owner_id", "task_id", "owner_agent_id", "workspace_id", "org_id"):
            v = keys.get(col)
            out.append(E.c[col].is_(None) if v is None else E.c[col] == v)
        return out

    def _duplicate(self, c: sa.Connection, caller: Caller, req: WriteRequest, keys: dict[str, Any], digest: str,
                   expired: sa.ColumnElement, now: datetime, *, include_confirmed: bool = True,
                   exact_match_only: bool = False, exclude_id: Optional[str] = None) -> Optional[sa.Row]:
        """합치거나 메아리로 거를 항목 — 같은 (범위, 열쇠, 종류) 안에서 (1) 원문 해시(`body_hash`)가 같거나, (2) 정규화한 본문
        (`echo_normalize`)이 같거나, (3) 뜻 · 기호 · 숫자 · 부정이 바뀌지 않은 근접 중복(`is_echo`)인 살아 있는 항목을 찾는다. 사람의
        쓰기는 원문 해시가 다를 때 미확정 후보(`inferred`)에 삼켜지지 않고 이미 확정된(`confirmed`) 항목의 메아리만 거른다. 행을 잠가
        상태를 지금 판으로 읽는다(P0-2). 쇠퇴 기한이 지난 후보(`expired` — `_expired_clause`)와는 합치지 않는다."""
        same = [*self._same_key(req, keys, now), ~expired]
        if exclude_id:
            same.append(E.c.id != exclude_id)
        if not include_confirmed:
            same.extend([E.c.status != "confirmed", ~_has_person_confirmed_revision()])
        if exact_match_only:
            wanted_tags = list(req.tags or [])
            exact_rows = c.execute(
                sa.select(*_ROW).select_from(_VIEW).where(*same, R.c.body_hash == digest, R.c.body == req.body)
                .order_by(E.c.created_at, E.c.id)
            ).all()
            cand = next((r for r in exact_rows if list(r.tags or []) == wanted_tags), None)
            if cand is None:
                return None
            locked = self._locked(c, sa.select(E.c.id).select_from(_VIEW).where(*same, E.c.id == cand.id), same)
            if locked is not None and locked.body == req.body and list(locked.tags or []) == wanted_tags:
                return locked
            return None
        exact = self._locked(c, sa.select(E.c.id).select_from(_VIEW).where(*same, R.c.body_hash == digest).order_by(E.c.created_at, E.c.id).limit(1),
                             [*same, R.c.body_hash == digest])
        if exact is not None:
            return exact
        echo_same = same if caller.is_agent else [*same, E.c.status == "confirmed"]
        seen: dict[str, sa.Row] = {}
        for r in c.execute(sa.select(*_ROW).select_from(_VIEW).where(*echo_same).order_by(E.c.created_at, E.c.id).limit(100)).all():
            seen[r.id] = r
        terms = " ".join(list(dict.fromkeys(_words(req.body)))[:32])
        if terms:
            for r in self._keyword(c, echo_same, terms, 64):
                seen.setdefault(r.id, r)
        echo = Echo(req.body)
        texts = [(r, echo_normalize(r.body)) for r in seen.values()]
        match = next((r for r, text in texts if text == echo.text), None) or next((r for r, text in texts if echo.near(text)), None)
        if match is None:
            return None
        return self._locked(c, sa.select(E.c.id).select_from(_VIEW).where(*echo_same, E.c.id == match.id), echo_same)

    @staticmethod
    def _locked(c: sa.Connection, query: sa.Select, where: list[sa.ColumnElement]) -> Optional[sa.Row]:
        """머리 행을 잠근 **뒤에** 판을 새로 읽는다 — 잠금을 기다린 문장의 판 칸은 문장을 시작할 때의 것이다(Read Committed 는 잠근 표만 다시 읽는다). 한 문장으로 읽으면 사람의 확정을 기다린 쓰기가 옛 상태로 확정을 덮어쓴다. 잠그는 사이 조건이 깨졌으면 없는 것이다."""
        locked = c.execute(query.with_for_update(of=E)).first()
        if locked is None:
            return None
        return c.execute(sa.select(*_ROW).select_from(_VIEW).where(*where, E.c.id == locked.id)).first()

    def _insert(self, c: sa.Connection, req: WriteRequest, keys: dict[str, Any], status: str, digest: str,
                prov: dict[str, Any], now: datetime) -> dict[str, Any]:
        mid = new_id()
        c.execute(sa.insert(E).values(
            id=mid, scope=req.scope, owner_id=keys.get("owner_id"), task_id=keys.get("task_id"),
            owner_agent_id=keys.get("owner_agent_id"),
            workspace_id=keys.get("workspace_id"), org_id=keys.get("org_id"), kind=req.kind, status=status,
            body=req.body, body_hash=digest, tags=req.tags, importance=req.importance, support=1,
            origin=prov["origin"], by_agent=prov["by_agent"], by_user=prov["by_user"], connection=prov["connection"],
            session_id=prov["session_id"], run_id=prov["run_id"], version=1, created_at=now, updated_at=now))
        c.execute(sa.insert(S).values(memory_id=mid, **prov))
        # 날짜 없는 새 사실은 저장한 순간부터 유효하다(PRD §5.1) — 사건 날짜를 안다는 주장이 아니다(`temporal_origin`). 날짜를 주면 그 구간이다(미래면 그때부터 보인다)
        dated = bool(req.valid_from or req.valid_to)
        revision = revisions.append(c, mid, version=1, values={"body": req.body, "body_hash": digest, "status": status, "tags": req.tags, "importance": req.importance},
                                    valid_from=req.valid_from if dated else now, valid_to=req.valid_to, recorded_at=now,
                                    origin="explicit" if dated else "write_time", operation="add", actor=prov)
        c.execute(sa.update(E).where(E.c.id == mid).values(latest_revision_id=revision))
        cat = category_of(req.tags)
        return {"id": mid, "scope": req.scope, "status": status, "merged": False, "support": 1, "_revision": revision,
                "task_id": keys.get("task_id"), **({"category": cat} if cat else {}), **_agent_key(keys.get("owner_agent_id")),
                **_team_keys(keys.get("workspace_id"), keys.get("org_id"))}

    def _merge(self, c: sa.Connection, caller: Caller, target: sa.Row, req: WriteRequest, digest: str,
               prov: dict[str, Any], now: datetime) -> dict[str, Any]:
        """먼저 있던 항목에 합치거나 메아리로 거른다. 원문 해시가 같고 이 세션에 꾸러미로 실어 준 항목이 아니면 출처 한 줄을 더하고
        support · 꼬리표 · 중요도 · 사용 시각을 갱신하며 사람이 쓴 경우 후보를 확정한다. 정규화 일치 · 근접 중복(`target.body_hash != digest`)
        이거나 이 세션이 이미 꾸러미로 받은 항목을 되쓴 메아리면 새 항목이나 출처를 더하지 않고 기존 `id` 만 돌려준다."""
        if target.body_hash != digest or self._is_injected(caller.session_id, target.id):
            cat = category_of(target.tags)
            return {"id": target.id, "scope": target.scope, "status": target.status, "merged": True,
                    "support": int(target.support), "task_id": target.task_id, **({"category": cat} if cat else {}),
                    **_agent_key(target.owner_agent_id), **_team_keys(target.workspace_id, target.org_id)}
        c.execute(sa.insert(S).values(memory_id=target.id, **prov))
        support = int(c.execute(sa.select(sa.func.count(sa.distinct(sa.func.coalesce(
            S.c.session_id, sa.literal("source:") + sa.cast(S.c.id, sa.Text))))).where(S.c.memory_id == target.id)
        ).scalar() or 1)
        status = "confirmed" if (target.status == "inferred" and not caller.is_agent) else target.status
        existing_tags = list(target.tags or [])
        has_cat = any(t in CATEGORY_TAGS for t in existing_tags)
        incoming = [t for t in req.tags if not (has_cat and t in CATEGORY_TAGS)]
        tags = list(dict.fromkeys([*existing_tags, *incoming]))[:TAGS_MAX]
        importance = max(float(target.importance), req.importance)
        version = int(target.version) + 1
        revision = target.revision_id
        # 값이 바뀔 때만 새 판이다 — support 와 사용 시각은 머리의 운영 칸이라 과거 판을 만들지 않는다(PRD §5.1)
        if status != target.status or tags != existing_tags or importance != float(target.importance):
            revision = revisions.snapshot(c, target, recorded_at=revisions.commit_time(c, target.id, now), version=version, operation="merge",
                                          actor=prov, status=status, tags=tags, importance=importance)
        # 같은 사실을 다시 쓴 것은 쓰인 것이다 — 쇠퇴의 시계를 다시 건다
        c.execute(sa.update(E).where(E.c.id == target.id).values(
            support=support, status=status, tags=tags, importance=importance, updated_at=now, last_used_at=now, version=version,
            latest_revision_id=revision))
        cat = category_of(tags)
        return {"id": target.id, "scope": target.scope, "status": status, "merged": True, "support": support, "_revision": revision,
                "task_id": target.task_id, **({"category": cat} if cat else {}), **_agent_key(target.owner_agent_id),
                **_team_keys(target.workspace_id, target.org_id)}

    def _replace_vector(self, c: sa.Connection, mid: str, model: str, vec: list[float], now: datetime, *, body_hash: str, fingerprint: str) -> bool:
        """그 항목 · 그 모델의 벡터 한 줄을 SAVEPOINT 안에서 바꾼다 — DB 가 그 벡터를 거절해도(검사를 빠져나간 값) 본문 · 출처는 남고 벡터만 빠진다(거짓). 연결 실패는 그대로 올린다(교차 검토 2차 P2-1)."""
        try:
            with c.begin_nested():
                c.execute(sa.delete(V).where(V.c.memory_id == mid, V.c.model == model))
                value = _vector_param("ev", vec) if c.dialect.name == "postgresql" else _vector_blob(vec)
                c.execute(sa.insert(V).values(memory_id=mid, model=model, dim=len(vec), embedding=value, created_at=now, body_hash=body_hash, fingerprint=fingerprint))
            return True
        except sa.exc.DBAPIError as exc:
            if db.is_connection_error(exc):
                raise
            _log.warning("memory vector skipped: %s", type(exc).__name__)
        except (OverflowError, ValueError) as exc:     # SQLite 의 float32 바이트로 못 바꾸는 값 — Postgres 에서는 DB 가 거절하는 자리
            _log.warning("memory vector skipped: %s", type(exc).__name__)
        return False

    # ── 읽기 · 잊기 · 상태 ────────────────────────────────────────────
    def _row(self, c: sa.Connection, mid: Any, *, lock: bool = False, scopes: Optional[Sequence[str]] = None) -> sa.Row:
        """그 id 의 행(`scopes` 를 주면 그 범위의 행만 — 팀 라우트가 개인 · 과제 기억에 닿지 않게)."""
        if not valid_id(mid):
            raise MemoryInvalid("Memory ids look like mem_ followed by 32 hex characters")
        q = sa.select(*_HEAD).where(E.c.id == mid)
        if scopes is not None:
            q = q.where(E.c.scope.in_(tuple(scopes)))
        row = c.execute(q.with_for_update() if lock else q).first()
        if row is None:
            raise MemoryNotFound("No memory with that id")
        return row

    @_db_errors
    def read(self, caller: Caller, mid: Any, *, scopes: Optional[Sequence[str]] = None) -> dict[str, Any]:
        eng = self.engine()
        now = self.now()
        view = self._inbox_view(now)
        closed = None if view is None else view[0]
        unknown = set() if view is None else set(view[1])
        with memdb.writing(eng).begin() as c:          # 읽기도 사용 시각을 적는다 — SQLite 는 처음부터 쓰기 잠금으로
            row = self._row(c, mid, lock=True, scopes=scopes)
            locks.require_read(c, caller, row, now)
            if (caller.is_agent and row.status == "inferred" and row.scope == "task"
                    and str(row.task_id or "").startswith("task_") and (view is None or row.task_id in unknown)):
                # 어느 Inbox Task 가 닫혔는지 모른다 — 검색 · 꾸러미처럼 에이전트의 id 읽기도 보류한다(폐기는 하지 않는다, 사용 시각도 그대로 —
                # 교차 검토 4차 P2-4). 사람은 관리용으로 읽을 수 있다
                raise MemoryUnavailable("The Inbox could not be read, so this task memory is held back until it can be")
            reason = _expiry_reason(row, now, closed)
            if reason and self._confirmed_by_person(c, row.id):
                reason = None                                  # 머리는 후보여도 사람이 확정한 판이 살아 있다 — 쇠퇴의 대상이 아니다(D545)
            if reason:
                # 기한이 지난 후보 — 읽기로 되살리지 않고 지금 폐기한다(전체 쇠퇴가 아직 돌지 않았어도, 1차 · 2차 P1-1)
                self._retire(c, row, now, reason)
            elif row.purged_at is None:
                c.execute(sa.update(E).where(E.c.id == row.id).values(last_used_at=now))
            shown = locks.fill(c, [self._shown(c, row.id, now)])[0]
            sources = c.execute(sa.select(S).where(S.c.memory_id == row.id).order_by(S.c.id).limit(20)).all()
        if caller.is_agent and policy.locked(row):
            locks.record(self, "memory_locked_read", caller, row, summary=f"Agent read a locked memory ({row.scope})")
        return self._entry(shown, now, sources=sources)

    @_db_errors
    def writers(self, mid: str) -> list[dict[str, Any]]:
        """그 항목을 쓰고 고친 쪽들의 서로 다른 출처(`origin` · `run_id`). `read` 와 달리 사용 시각을 적지 않아, 보여 줄지 정하려고 묻기만 할 때 쓴다(D771)."""
        with self.engine().connect() as c:
            rows = c.execute(sa.select(S.c.origin, S.c.run_id).where(S.c.memory_id == mid).distinct()).all()
        return [{"origin": r.origin, "run_id": r.run_id} for r in rows]

    @staticmethod
    def _shown(c: sa.Connection, mid: str, now: datetime) -> SimpleNamespace:
        """항목 하나의 지금 모습 — 머리에 지금 유효한 판을 얹는다. 유효한 판이 없으면(효력이 끝났거나 아직 시작 전) 본문 없이 현재가 아니라고 말한다(PRD §7)."""
        head = c.execute(sa.select(*_HEAD).where(E.c.id == mid)).first()
        return MemoryStore._with_revision(dict(head._mapping), revisions.visible(c, mid, now))

    @staticmethod
    def _shown_many(c: sa.Connection, ids: Iterable[str], now: datetime) -> dict[str, SimpleNamespace]:
        """`_shown` 의 여러 항목 판 — 항목마다 두 번 묻지 않고 묶음(`revisions.MANY`)마다 머리 한 번 · 지금 유효한 판 한 번으로 읽는다. 답은 항목마다
        `_shown` 이 내는 것과 같다. 그사이 지워져 머리가 없는 id 는 답에 없다 — 부르는 쪽이 없는 항목으로 다룬다."""
        wanted = list(dict.fromkeys(ids))
        out: dict[str, SimpleNamespace] = {}
        for start in range(0, len(wanted), revisions.MANY):
            heads = c.execute(sa.select(*_HEAD).where(E.c.id.in_(wanted[start:start + revisions.MANY]))).all()
            current = revisions.visible_many(c, [head.id for head in heads], now)
            for head in heads:
                out[head.id] = MemoryStore._with_revision(dict(head._mapping), current.get(head.id))
        return out

    @staticmethod
    def _with_revision(data: dict[str, Any], rev: Optional[Any]) -> SimpleNamespace:
        """머리의 칸(`data`)에 지금 유효한 판을 얹는다 — `_shown` · `_shown_many` 가 함께 쓰는 한 곳이다."""
        if rev is None:
            data.update(body=None, not_current=True, revision_id=None, valid_from=None, valid_to=None, recorded_at=None, temporal_origin=None)
        else:
            data.update({name: getattr(rev, name) for name in (*revisions.PAYLOAD, "revision_id", "valid_from", "valid_to", "recorded_at", "temporal_origin")})
        return SimpleNamespace(**data)

    @staticmethod
    def _revision_to_change(c: sa.Connection, head: Any, now: datetime) -> sa.Row:
        """상태를 바꿀 판 — 지금 유효한 판, 없으면 마지막에 낸 판."""
        return revisions.visible(c, head.id, now) or c.execute(sa.select(R).where(R.c.revision_id == head.latest_revision_id)).first()

    def _retire(self, c: sa.Connection, head: Any, now: datetime, reason: str, *,
                operation: str = "decay", actor: Optional[Mapping[str, Any]] = None) -> None:
        version = int(head.version) + 1
        revision = revisions.retire_all(c, head.id, self._revision_to_change(c, head, now), recorded_at=revisions.commit_time(c, head.id, now), version=version,
                                        operation=operation, actor=actor or {})
        c.execute(sa.update(E).where(E.c.id == head.id).values(status="retired", retired_at=now, retired_reason=reason, updated_at=now, version=version,
                                                               latest_revision_id=revision))

    @_db_errors
    def forget(self, caller: Caller, mid: Any, *, scopes: Optional[Sequence[str]] = None) -> dict[str, Any]:
        _check_writable(caller)
        eng = self.engine()
        with memdb.writing(eng).begin() as c:
            row = self._row(c, mid, lock=True, scopes=scopes)          # 판단과 지우기 사이에 사람의 확정이 끼지 못한다(P0-2)
            pol = policy.policy(row.scope)
            pol.require_read(caller, row)
            if not self._may_change(c, pol, caller, row):
                raise MemoryDenied(pol.change_refusal(caller))
            jobs.cancel_for(c, row.id, now=self.now())
            c.execute(sa.delete(E).where(E.c.id == row.id))
        result = {"id": row.id, "scope": row.scope, "status": row.status, "forgotten": True, "task_id": row.task_id,
                  **_agent_key(row.owner_agent_id), **_team_keys(row.workspace_id, row.org_id)}
        self._audit("memory_forgotten", caller, result, summary=f"Memory forgotten ({row.scope})")
        return result

    def _require_shared_replay(self, c: sa.Connection, caller: Caller, result: dict[str, Any]) -> None:
        if "shared" in result:
            policy.policy("task").require_read(caller, self._row(c, result["shared"]["id"]))

    def _attach_share(self, c: sa.Connection, caller: Caller, result: dict[str, Any], target_task: Optional[str],
                      *, now: datetime, expired: Optional[sa.ColumnElement], source_at: Optional[datetime] = None) -> None:
        if target_task is not None:
            assert expired is not None
            result["shared"], result["_share_job"] = self._share_in_tx(
                c, caller, result["id"], target_task, now=now, expired=expired, source_at=source_at,
            )

    def _finish_attached_share(self, caller: Caller, result: dict[str, Any]) -> None:
        if "shared" in result:
            self._embed_after_commit(result.pop("_share_job", None))
            self._audit("memory_shared", caller, result["shared"], summary="Agent memory shared to task")

    def _share_in_tx(self, c: sa.Connection, caller: Caller, mid: Any, target_task: str, *,
                     now: datetime, expired: sa.ColumnElement, source_at: Optional[datetime] = None, extra_tags: Sequence[str] = (),
                     chosen_importance: Optional[float] = None, req_id: Optional[str] = None
                     ) -> tuple[dict[str, Any], Optional[str]]:
        """원본 권한 검사, Task 복사, 링크, 요청 기록을 호출자의 트랜잭션에서 수행한다."""
        from backend.memory import graph as memory_graph, task_access

        task_pol = policy.policy("task")
        status = policy.write_status(caller)
        row = self._row(c, mid, lock=True)
        policy.policy(row.scope).require_read(caller, row)
        if row.scope != "agent":
            raise MemoryInvalid("Only agent memories can be shared to a task")
        if row.purged_at is not None or row.status == "retired":
            raise MemoryInvalid("Only an active agent memory can be shared")
        shown = revisions.visible(c, row.id, source_at or now)
        if shown is None or not shown.body:
            raise MemoryInvalid("Only an active agent memory can be shared")
        source_id = row.id
        source_kind = row.kind
        source_body = shown.body
        merged_tags = list(dict.fromkeys([*(shown.tags or []), *extra_tags]))[:16]
        final_importance = float(shown.importance) if chosen_importance is None else chosen_importance
        req = checked_request(WriteRequest(
            scope="task", body=source_body, kind=source_kind, tags=merged_tags,
            importance=final_importance, task_id=target_task, request_id=req_id,
            given=frozenset({"scope", "body", "kind", "tags", "importance", "task_id"}),
        ))
        keys = task_pol.write_columns(caller, req)
        if (caller.is_owner and task_access.is_delegated_task(target_task)
                and not task_access.evaluate_task_access(target_task, caller).can_write):
            raise MemoryDenied("This caller cannot share memory to that task")
        if c.dialect.name == "postgresql":
            lock = (f"task|{keys.get('owner_id') or ''}|{keys.get('task_id') or ''}|"
                    f"|{keys.get('workspace_id') or ''}|{keys.get('org_id') or ''}|{req.kind}")
            c.execute(sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": lock})
        answered = self._prior_answer(c, caller, req, {**keys, "shared_from": source_id})
        if answered is not None:
            task_pol.require_read(caller, self._row(c, answered["id"]))
            return answered, None
        digest = body_hash(req.body)
        target_emb = self._embedding_target("task", keys, caller)
        prov = self._provenance(caller, keys.get("task_id"), now)
        found = self._duplicate(c, caller, req, keys, digest, expired, now)
        if found is not None:
            written = self._merge(c, caller, found, req, digest, prov, now)
        else:
            self._check_connection_room(c, caller)
            written = self._insert(c, req, keys, status, digest, prov, now)
        job = self._enqueue_embedding(c, written, target_emb, digest, now)
        link_doc = memory_graph._link_in_tx(c, caller, written["id"], source_id, "derived_from", now)
        link_id = link_doc["id"]
        clean_written = {k: v for k, v in written.items() if not k.startswith("_")}
        out: dict[str, Any] = {
            **clean_written,
            "root_task_id": clean_written.get("task_id"),
            "shared_from": source_id,
            "source_memory_id": source_id,
            "link_id": link_id, "link": link_doc,
        }
        self._remember_answer(c, caller, req, out, now, {**keys, "shared_from": source_id})
        return out, job

    @_db_errors
    def share_to_task(self, caller: Caller, mid: Any, task_id: Any, *, tags: Any = None,
                      importance: Any = None, request_id: Any = None) -> dict[str, Any]:
        """에이전트의 개별 기억 한 건을 고른 Task 의 공유 맥락으로 복사한다."""
        _check_writable(caller)
        target_task = check_task_id(task_id, required=True)
        extra_tags = check_tags(tags) if tags is not None else []
        chosen_importance = check_importance(importance) if importance is not None else None
        req_id = check_request_id(request_id)
        self.maybe_decay()
        now = self.now()
        expired = self._expired_clause(now)
        with memdb.writing(self.engine()).begin() as c:
            out, job = self._share_in_tx(c, caller, mid, target_task, now=now, expired=expired, extra_tags=extra_tags,
                                         chosen_importance=chosen_importance, req_id=req_id)
        self._embed_after_commit(job)
        self._audit("memory_shared", caller, out, summary=f"Agent memory shared to task ({out.get('task_id')})")
        return out

    @_db_errors
    def set_status(self, caller: Caller, mid: Any, status: Any, *, scopes: Optional[Sequence[str]] = None) -> dict[str, Any]:
        """사람의 확정 · 폐기 · 되살리기(#37 §8.4). 에이전트는 확정하지 못한다 — 사람 밖에서 확정되는 길 0(D157). 되살리기는 폐기
        30일 안에서만이다(그 뒤는 본문이 지워졌거나 곧 지워진다)."""
        _check_writable(caller)
        if caller.is_agent:
            raise MemoryDenied("Only a person can confirm, retire or restore a memory")
        if status not in ("confirmed", "retired", "inferred"):
            raise MemoryInvalid("status must be confirmed, retired or inferred (restore)")
        eng = self.engine()
        now = self.now()
        with memdb.writing(eng).begin() as c:
            row = self._row(c, mid, lock=True, scopes=scopes)
            pol = policy.policy(row.scope)
            pol.require_read(caller, row)
            if not pol.can_manage(caller, row):
                raise MemoryDenied(pol.change_refusal(caller))
            if row.purged_at is not None or (row.status == "retired" and status == "inferred"
                                             and now - _aware(row.retired_at or now) > PURGE_RETIRED):
                raise MemoryInvalid("This memory was retired more than 30 days ago and can no longer be restored")
            allowed = {"confirmed": {"inferred"}, "retired": {"inferred", "confirmed"}, "inferred": {"retired"}}
            if row.status == status:
                return self._entry(locks.fill(c, [self._shown(c, row.id, now)])[0], now)
            if row.status not in allowed[status]:
                raise MemoryInvalid(f"A {row.status} memory cannot become {status}")
            version = int(row.version) + 1
            # 지금 유효한 판의 사건 구간 그대로 새 상태의 판을 더한다 — 그 시각 전의 관점에서는 옛 상태로 남는다(PRD §5.1). 폐기와 되살리기는 항목 전체의 일이라 끝나지 않은 구간까지 함께 간다
            target = self._revision_to_change(c, row, now)
            stamp = {"recorded_at": revisions.commit_time(c, row.id, now), "version": version, "operation": "status", "actor": self._provenance(caller, row.task_id, now)}
            revision = (revisions.retire_all(c, row.id, target, **stamp) if status == "retired"
                        else revisions.restore_all(c, row.id, target, status=status, **stamp) if row.status == "retired"
                        else revisions.snapshot(c, target, status=status, **stamp))
            values: dict[str, Any] = {"status": status, "updated_at": now, "version": version, "latest_revision_id": revision}
            if status == "retired":
                values.update(retired_at=now, retired_reason="person")
            else:
                # 확정 · 되살리기는 사람이 쓴 것이다 — 쇠퇴의 시계를 다시 건다(안 그러면 되살린 옛 후보가 다음 쇠퇴에서 바로 폐기된다)
                values.update(retired_at=None, retired_reason=None, last_used_at=now)
            c.execute(sa.update(E).where(E.c.id == row.id).values(**values))
            row = locks.fill(c, [self._shown(c, row.id, now)])[0]
        self._audit("memory_status", caller, {"id": row.id, "scope": row.scope, "status": status, "task_id": row.task_id,
                                              **_agent_key(row.owner_agent_id), **_team_keys(row.workspace_id, row.org_id)},
                    summary=f"Memory {status} ({row.scope})")
        return self._entry(row, now)

    # ── 잠근 기억(D785) ─────────────────────────────────────────────
    # 규칙은 `locks` 에 있다 — 여기서는 닿지 못한 DB 를 저장소의 말(`MemoryUnavailable`)로 바꿀 뿐이다
    @_db_errors
    def set_lock(self, caller: Caller, mid: Any, *, locked: Any, name: Any = None, scopes: Optional[Sequence[str]] = None) -> dict[str, Any]:
        return locks.set_lock(self, caller, mid, locked=locked, name=name, scopes=scopes)

    @_db_errors
    def ask_to_read(self, caller: Caller, mid: Any, reason: Any) -> dict[str, Any]:
        return locks.ask(self, caller, mid, reason)

    @_db_errors
    def answer_request(self, caller: Caller, access_id: Any, decision: Any) -> dict[str, Any]:
        return locks.decide(self, caller, access_id, decision)

    @_db_errors
    def read_requests(self, caller: Caller) -> dict[str, list[dict[str, Any]]]:
        return locks.listing(self, caller)

    @_db_errors
    def opened_locked(self, sessions: Iterable[str]) -> bool:
        return locks.opened(self, sessions)

    # ── 검색 ────────────────────────────────────────────────────────
    @staticmethod
    def _past_view(q: SearchQuery, now: datetime) -> Optional[tuple[datetime, Optional[datetime]]]:
        """과거 시점 질의의 (as_of, known_at), 아니면 None. 꺼진 계층이면 409 다(PRD §8). 시스템 시각은 지금까지만 — 조금 앞선 값은 지금으로 받고 더 먼 미래는 400 이다(PRD §7). 사건 시각은 미래도 된다(예약을 미리 본다)."""
        as_of, known_at = check_instant(q.as_of, "as_of"), check_instant(q.known_at, "known_at")
        if as_of is None and known_at is None:
            return None
        if not memory_settings.enabled("temporal"):
            raise TierOff(TEMPORAL_OFF)
        if known_at is not None and known_at > now + KNOWN_AT_SKEW:
            raise MemoryInvalid("known_at cannot be in the future")
        return as_of or now, None if known_at is None else min(known_at, now)

    def _filters(self, caller: Caller, q: SearchQuery, now: datetime, dialect: str = "postgresql", *,
                 skipped_scopes: Optional[dict[str, str]] = None, sealed: Optional[bool] = False) -> list[sa.ColumnElement]:
        """`sealed` 는 잠근 기억(D785)을 다루는 법이다 — 거짓이면 뺀다, 참이면 그것만, None 이면 함께(`policy.access_clause`). 거짓이 아닌 값은 화면 앞의 사람이 찾을 때만 준다."""
        scopes = [check_scope(s) for s in (q.scopes or policy.enabled_scopes())]
        statuses = q.statuses or ["inferred", "confirmed"]
        if set(statuses) - {"inferred", "confirmed", "retired"}:
            raise MemoryInvalid("status filter takes inferred, confirmed and retired")
        past = self._past_view(q, now)
        # 상태 — 살아 있는 항목은 그 판의 상태로, 폐기는 항목의 상태로 고른다(폐기는 항목 전체의 일이다 — 다른 구간의 판이 되살리지 못한다)
        live = [s for s in statuses if s != "retired"]
        wanted = [sa.and_(E.c.status != "retired", R.c.status.in_(live))] if live else []
        if "retired" in statuses:
            wanted.append(E.c.status == "retired")
        if past is None:
            out = [policy.access_clause(caller, scopes, E, implicit=not q.scopes, skipped=skipped_scopes, sealed=sealed), sa.or_(*wanted), E.c.purged_at.is_(None),
                   ~self._expired_clause(now), revisions.current(now)]
        else:
            # 그때의 관점 — 판의 상태로 고른다(지금 폐기됐어도 그때는 살아 있었다). 권한 · 잊기 · purge 는 지금의 것이 과거보다 먼저다(PRD §7)
            out = [policy.access_clause(caller, scopes, E, implicit=not q.scopes, skipped=skipped_scopes, sealed=sealed), R.c.status.in_(statuses), E.c.purged_at.is_(None), revisions.at_time(*past)]
        if q.kinds:
            out.append(E.c.kind.in_([check_kind(k) for k in q.kinds]))
        if q.task_id:
            from backend.memory import task_access

            wanted_task = check_task_id(q.task_id)
            if task_access.is_delegated_task(wanted_task):
                perms = task_access.task_permissions(wanted_task)
                if perms is not None and perms.lineage_ids:
                    out.append(E.c.task_id.in_(sorted(perms.lineage_ids)))
                else:
                    out.append(E.c.task_id == wanted_task)
            else:
                from backend.memory import contexts

                out.append(E.c.task_id.in_(contexts.spellings(wanted_task)))
        place = check_place(q.place)
        if place:
            from backend.memory import contexts

            of_project = sa.func.coalesce(E.c.task_id, "").startswith(contexts.PROJECT, autoescape=True)
            out += [E.c.scope == "task", of_project if place == "project" else sa.not_(of_project)]
        if q.owner_agent_id:
            out.append(E.c.owner_agent_id == check_owner_agent_id(q.owner_agent_id))
        if q.workspace_id:
            out.append(E.c.workspace_id == check_workspace_id(q.workspace_id))
        if q.org_id:
            out.append(E.c.org_id == check_org_id(q.org_id))
        if q.agent:
            # 처음 쓴 쪽만이 아니라 합쳐진 쓰기의 출처도 본다 — 같은 사실을 나중에 쓴 에이전트도 자기 기억으로 찾는다(P1-4). 그 에이전트만의 기억(범위 `agent`)은
            # 사람이 써 준 것도 싣는다. 한 에이전트가 Chat 과 팀에서 다른 id 로 쓰므로 쉼표로 여럿을 받는다(D770)
            agents = [check_agent(a) for a in q.agent.split(",") if a]
            own = [f"{kind}:{a}" for a in agents for kind in ("personal", "roster")]
            out.append(sa.or_(E.c.by_agent.in_(agents), E.c.connection.in_(agents), E.c.owner_agent_id.in_(own),
                              sa.exists().where(S.c.memory_id == E.c.id,
                                                sa.or_(S.c.by_agent.in_(agents), S.c.connection.in_(agents)))))
        if q.tags:
            # 꼬리표는 보여 줄 판의 것으로 잰다(D544) — 머리의 꼬리표로 재면 과거 시점이 오늘의 꼬리표로 걸러진다
            if dialect == "postgresql":
                out.append(R.c.tags.op("@>")(sa.cast(sa.literal(json.dumps(q.tags)), JSONB)))
            else:
                # SQLite — 꼬리표마다 `json_each` 로 그 값이 배열에 있는가(모두 있어야 한다, Postgres 의 `@>` 와 같다)
                for tag in q.tags:
                    each = sa.func.json_each(R.c.tags).table_valued("value", joins_implicitly=True)
                    out.append(sa.exists(sa.select(sa.literal(1)).select_from(each).where(each.c.value == tag)))
        categories = check_categories(q.categories)
        if categories or q.uncategorized:
            cat_tags = [f"{CATEGORY_TAG_PREFIX}{cat}" for cat in categories] if categories else sorted(CATEGORY_TAGS)
            if dialect == "postgresql":
                has_one = sa.or_(*(R.c.tags.op("@>")(sa.cast(sa.literal(json.dumps([t])), JSONB)) for t in cat_tags))
            else:
                each = sa.func.json_each(R.c.tags).table_valued("value", joins_implicitly=True)
                has_one = sa.exists(sa.select(sa.literal(1)).select_from(each).where(each.c.value.in_(cat_tags)))
            out += [has_one] if categories else [E.c.kind == "semantic", sa.not_(has_one)]
        if q.since:
            out.append(E.c.created_at >= _aware(q.since))
        if q.until:
            out.append(E.c.created_at < _aware(q.until))
        return out

    def search(self, caller: Caller, q: SearchQuery, *, skip_decay: bool = False, offset: int = 0) -> dict[str, Any]:
        """성격(`categories`)으로 거른 에이전트에게는 성격이 적히지 않은 기억도 뒤에 싣는다(D916). 0.7.13 앞의 기억에는 성격이 없어서, 거르기만 하면 그때 정한 것을
        없는 줄 안다. 사람의 화면은 고른 성격만 보인다."""
        found = self._search(caller, q, skip_decay=skip_decay, offset=offset)
        room = max(1, min(int(q.limit or 10), SEARCH_LIMIT_MAX)) - len(found["results"])
        if caller.is_agent and q.categories and q.mode != "semantic" and room > 0 and not offset:
            rest = dataclasses.replace(q, categories=None, uncategorized=True, mode="keyword", limit=room)
            found["results"] += self._search(caller, rest, skip_decay=True)["results"]
        return found

    @_db_errors
    def _search(self, caller: Caller, q: SearchQuery, *, skip_decay: bool = False, offset: int = 0) -> dict[str, Any]:
        if q.mode not in ("keyword", "semantic", "hybrid"):
            raise MemoryInvalid("mode must be keyword, semantic or hybrid")
        limit = max(1, min(int(q.limit or 10), SEARCH_LIMIT_MAX))
        eng = self.engine()
        if not skip_decay:
            self.maybe_decay()
        now = self.now()
        text = (q.query or "").strip()
        semantic_note = None
        vec = None
        skipped_scopes: dict[str, str] = {}
        where = self._filters(caller, q, now, eng.dialect.name, skipped_scopes=skipped_scopes)   # 거르기 값을 먼저 잰다 — 틀린 요청이 임베딩 끝점까지 가지 않게
        past = self._past_view(q, now)
        if past is not None:
            # 벡터는 지금 판의 것이라 옛 판과 비교할 수 없다 — 과거 시점은 키워드로만 찾고 말한다(PRD 의 판별 벡터는 뒤의 일이다)
            if q.mode == "semantic":
                raise SemanticUnavailable("Semantic search cannot look at a past time. Use keyword search")
            q = dataclasses.replace(q, mode="keyword")
        if text and q.mode != "keyword" and self._keyword_only(caller):
            # 공유 자리의 검색어는 주인의 임베딩 끝점으로 보내지 않는다(D599) — 섞어 찾기는 키워드로 내려가고 의미 검색은 거절한다
            if q.mode == "semantic":
                raise SemanticUnavailable(KEYWORD_ONLY)
            q, semantic_note = dataclasses.replace(q, mode="keyword"), KEYWORD_ONLY_NOTE
        if text and q.mode != "keyword":
            # 키워드 모드는 임베딩을 부르지 않는다 — 검색어가 임베딩 끝점으로 나가는 길을 필요할 때로만 좁힌다. 끝점을 기다리는 동안
            # 연결을 쥐지 않도록 질의 벡터를 먼저 짓는다(R10-P3-1)
            vec, semantic_note = self._query_vector(eng, text, required=q.mode == "semantic")
        locked_names: list[dict[str, str]] = []
        locked_more = 0
        with eng.connect() as c:
            if not text:
                start_offset = max(0, int(offset))
                order = (E.c.updated_at.desc(), E.c.id.asc())
                # 화면 앞의 사람의 목록에는 잠근 기억도 제자리에 선다(D785)
                listed = self._filters(caller, q, now, eng.dialect.name, sealed=None) if caller.present else where
                rows = c.execute(
                    sa.select(*_ROW).select_from(_VIEW).where(*listed).order_by(*order).limit(limit).offset(start_offset)
                ).all()
                scored = [(r, None) for r in locks.fill(c, rows)]
                mode = "recent"
            else:
                mode = q.mode if vec is not None or q.mode == "keyword" else "keyword"
                lists: list[list[sa.Row]] = []
                if q.mode in ("keyword", "hybrid"):
                    lists.append(self._keyword_recall(c, where, text, CANDIDATES if q.mode == "hybrid" else limit))
                if vec is not None and q.mode in ("semantic", "hybrid"):
                    lists.append(self._semantic(c, where, vec, CANDIDATES if q.mode == "hybrid" else limit))
                if caller.present and q.mode != "semantic":
                    lists.append(self._locked_matches(c, self._filters(caller, q, now, eng.dialect.name, sealed=True), text))
                scored = _fuse(lists)
                if scored and past is None and q.mode != "semantic":
                    scored = self._graph_expand(c, where, scored, limit)
                else:
                    scored = scored[:limit]
            if scored and past is None:
                scored = self._demote_superseded(c, caller, scored)
            if caller.is_agent:
                locked_names, locked_more = locks.names(c, caller, q.scopes, terms=_plain_terms(text)[0] if text else ())
        out: dict[str, Any] = {"mode": mode, "semantic": semantic_note or ("ready" if mode in ("semantic", "hybrid") else None),
                               "results": [self._entry(r, now, score=s) for r, s in scored]}
        if locked_names:
            out["locked"] = locked_names
        if locked_more:
            out["locked_more"] = locked_more
        if skipped_scopes:
            out["skipped_scopes"] = skipped_scopes
        if past is not None:
            out["as_of"], out["known_at"] = _iso_exact(past[0]), _iso_exact(past[1] or now)
        return out

    @staticmethod
    def _locked_matches(c: sa.Connection, where: list, text: str) -> list[Any]:
        """사람이 찾는 말에 맞는 잠근 기억(D785) — 글이 색인에 없으므로 닿는 것을 읽어 여기서 견준다. 사람이 하나씩 잠근 것이라 수가 적다(`locks.ROWS_MAX`)."""
        rows = c.execute(sa.select(*_ROW).select_from(_VIEW).where(*where).order_by(E.c.updated_at.desc(), E.c.id).limit(locks.ROWS_MAX)).all()
        if not rows:
            return []
        terms, excluded = _plain_terms(text)
        return locks.matching(locks.fill(c, rows), terms, excluded)

    # ── 이력 ────────────────────────────────────────────────────────
    @_db_errors
    def history(self, caller: Caller, mid: Any, *, limit: int = 20, offset: int = 0, scopes: Optional[Sequence[str]] = None) -> dict[str, Any]:
        """한 항목의 판들 — 최신 판부터 시스템 시각 순(PRD §8). 다음 쪽은 `next_offset`, 마지막 쪽이면 None. 지금의 권한이 그때의 권한보다 먼저고, 지운 본문은 비어 있다. P0 에서 넘어온 항목의 그 전 이력은 없다고 말한다(`history_complete`, PRD §11-3)."""
        if not memory_settings.enabled("temporal"):
            raise TierOff(TEMPORAL_OFF)
        eng = self.engine()
        with eng.connect() as c:
            head = self._row(c, mid, scopes=scopes)
            policy.policy(head.scope).require_read(caller, head)
            total = int(c.execute(sa.select(sa.func.count()).select_from(R).where(R.c.memory_id == head.id)).scalar() or 0)
            # 최신 판부터다 — 오래된 순이면 기본 한 쪽에서 최근 변경을 읽을 수 없다. 한 번에 고친 조각끼리는 뒤 구간이 먼저다
            start = max(0, int(offset))
            rows = c.execute(sa.select(R).where(R.c.memory_id == head.id).order_by(R.c.recorded_at.desc(), R.c.version.desc(), sa.nulls_last(R.c.valid_from.desc()), R.c.revision_id.desc())
                             .limit(max(1, min(int(limit), SEARCH_LIMIT_MAX))).offset(start)).all()
            legacy = c.execute(sa.select(sa.func.min(R.c.recorded_at)).where(R.c.memory_id == head.id, R.c.temporal_origin == "legacy_unknown")).scalar()
            sealed = locks.texts(c, [head.id]) if policy.locked(head) else {}      # 화면 앞의 사람만 여기까지 온다(`require_read`, D785)
        out: dict[str, Any] = {"id": head.id, "version": int(head.version), "total": total, "next_offset": start + len(rows) if start + len(rows) < total else None,
                               "history_complete": legacy is None, "revisions": [
            {"revision_id": r.revision_id, "version": int(r.version), "operation": r.operation, "status": r.status, "body": sealed.get((r.memory_id, r.body_hash or ""), r.body), "tags": list(r.tags or []),
             "importance": float(r.importance), "valid_from": _iso_exact(r.valid_from), "valid_to": _iso_exact(r.valid_to), "recorded_at": _iso_exact(r.recorded_at),
             "invalidated_at": _iso_exact(r.invalidated_at), "temporal_origin": r.temporal_origin, "supersedes_revision_id": r.supersedes_revision_id,
             "provenance": {"agent": r.by_agent, "person": r.by_user, "connection": r.connection, "session_id": r.session_id, "run_id": r.run_id}} for r in rows]}
        if legacy is not None:
            out["history_start"] = _iso_exact(legacy)
        return out

    def _query_vector(self, eng: sa.Engine, text: str, *, required: bool,
                      bound: Optional[float] = None) -> tuple[Optional[list[float]], Optional[str]]:
        """질의 벡터와, 못 지었으면 그 까닭. 표 확인만 짧은 연결로 하고, 임베딩 끝점은 연결을 돌려준 뒤에 부른다(R10-P3-1)."""
        sel = self.selection()
        vectors = False
        if sel.embedder is not None:
            with eng.connect() as c:
                self._deadline(c, bound)
                vectors = self.vectors_ready(c)
        if sel.embedder is None or not vectors:
            reason = self._semantic_reason(vectors, sel)
            if required:
                raise SemanticUnavailable("Semantic search is not available: " + reason)
            return None, reason
        vec = self._embed(text)
        if vec is None:
            reason = "the embedding endpoint did not return a usable vector"
            if required:
                raise SemanticUnavailable("Semantic search is not available: " + reason)
            return None, reason
        return vec, None

    @staticmethod
    def _graph_expand(c: sa.Connection, where: list, scored: list[tuple[sa.Row, float]], limit: int) -> list[tuple[sa.Row, float]]:
        """1-hop 지식 그래프 이웃 확장(HippoRAG PPR 착안).

        상위 직접 일치(seed) 항목과 `memory_links` 로 이어진 이웃 중 동일한 권한 · 필터(`where`)를
        통과하는 항목을 감쇠 점수로 덧붙여, 키워드가 달라도 에이전트 간 연결된 결정 · 맥락을 함께 회상한다.
        """
        if not scored or len(scored) >= limit:
            return scored[:limit]
        seeds = scored[:8]
        seed_scores = {r.id: float(s) for r, s in seeds}
        existing = {r.id for r, _ in scored}
        seed_ids = list(seed_scores)
        edges = c.execute(
            sa.select(L.c.source_id, L.c.target_id, L.c.relation)
            .where(sa.or_(L.c.source_id.in_(seed_ids), L.c.target_id.in_(seed_ids)))
            .limit(64)
        ).all()
        if not edges:
            return scored[:limit]
        rel_weight = {"supports": 1.0, "derived_from": 0.95, "supersedes": 0.9, "part_of": 0.9, "related": 0.85}
        deg: dict[str, int] = {}
        for e in edges:
            deg[e.source_id] = deg.get(e.source_id, 0) + 1
            deg[e.target_id] = deg.get(e.target_id, 0) + 1
        min_direct = min(float(s) for _, s in scored)
        propagated: dict[str, float] = {}
        for e in edges:
            w = rel_weight.get(e.relation)
            if not w:
                continue
            # `supersedes` 는 옛 기억(target)이 맞았을 때 새 기억(source)만 끌어올리고, 새 기억에서 옛 기억을 다시 끌어오지 않는다
            pairs = ((e.target_id, e.source_id),) if e.relation == "supersedes" else ((e.source_id, e.target_id), (e.target_id, e.source_id))
            for src, dst in pairs:
                if src in seed_scores and dst not in existing:
                    gain = 0.35 * w * seed_scores[src] / max(1, deg.get(src, 1))
                    propagated[dst] = propagated.get(dst, 0.0) + gain
        if not propagated:
            return scored[:limit]
        candidates = sorted(propagated, key=lambda mid: (-propagated[mid], mid))[:max(1, limit - len(scored)) * 2]
        neighbor_rows = c.execute(sa.select(*_ROW).select_from(_VIEW).where(*where, E.c.id.in_(candidates))).all()
        if not neighbor_rows:
            return scored[:limit]
        by_id = {r.id: r for r in neighbor_rows}
        # 직접 일치 순위를 뒤집지 않도록 확장 점수는 최소 직접 일치 점수보다 작게 정규화한다
        max_prop = max(propagated[mid] for mid in by_id) or 1.0
        scale = (min_direct * 0.85) / max_prop if min_direct > 0 else 1.0
        added = sorted(
            ((by_id[mid], min(propagated[mid] * scale, min_direct * 0.85 if min_direct > 0 else propagated[mid])) for mid in by_id),
            key=lambda x: (-x[1], x[0].id),
        )
        return [*scored, *added][:limit]

    @staticmethod
    def _keyword(c: sa.Connection, where: list, text: str, limit: int) -> list[sa.Row]:
        if c.dialect.name == "sqlite":
            match = fts_match(text)
            if match is None:
                return []
            return MemoryStore._sqlite_keyword(c, where, match, limit)
        query = websearch_query(text)
        if query is None:
            return []
        tsq = sa.func.websearch_to_tsquery(_TS_CONFIG, query)
        return c.execute(sa.select(*_ROW).select_from(_VIEW).where(*where, R.c.search_tsv.op("@@")(tsq))
                         .order_by(sa.func.ts_rank_cd(R.c.search_tsv, tsq).desc(), E.c.updated_at.desc(), E.c.id)
                         .limit(limit)).all()

    @staticmethod
    def _sqlite_keyword(c: sa.Connection, where: list, match: str, limit: int) -> list[sa.Row]:
        fts = sa.table("memory_revision_fts", sa.column("revision_id"), sa.column("rowid"))
        index = sa.literal_column("memory_revision_fts")
        return c.execute(sa.select(*_ROW, fts.c.rowid.label("fts_rowid"))
                         .select_from(_VIEW.join(fts, fts.c.revision_id == R.c.revision_id))
                         .where(*where, index.op("MATCH")(match))
                         .order_by(sa.func.bm25(index), E.c.updated_at.desc(), E.c.id).limit(limit)).all()

    def _keyword_recall(self, c: sa.Connection, where: list, text: str, limit: int) -> list[sa.Row]:
        """SQLite 읽기에서만 한국어의 꼴들을 보탠다(`memory/korean.py`). 중복 병합은 기존 `_keyword` 를 쓴다."""
        terms = _recall_terms(text) if c.dialect.name == "sqlite" else []
        extra = {form for exact, forms in terms for form in forms - exact}
        if not extra:
            return self._keyword(c, where, text, limit)

        # 흔한 원형 낱말만 맞는 결과가 있어도 조사 · 말끝이 붙어서만 맞는 후보를 가져온다.
        exact_rows = self._keyword(c, where, text, CANDIDATES)
        more = self._sqlite_keyword(c, where, korean.match(extra), CANDIDATES)
        if not more and not korean.written(text):
            return exact_rows[:limit]                       # 한글이 없는 질의는 한국어 꼴로 찾은 글이 없으면 BM25 순서 그대로다
        rows = {row.id: row for row in exact_rows}
        for row in more:
            rows.setdefault(row.id, row)
        if not rows:
            return []

        # 다른 꼴로 찾은 글이 없어도 다시 줄 세운다 — BM25 는 많이 맞은 긴 글보다 한 낱말을 되풀이한 짧은 글을 앞세울 수 있다. 일치는
        # 찾을 때와 같은 FTS 색인에 검색어마다 물어 센다 — 낱말 경계(밑줄 · 문장 부호)와 영어 어간(Porter)이 검색과 같고, 검색이 쓴 검색어를 빼지 않는다.
        # `+rowid` 는 후보 거르기를 색인 밖에서 한다 — rowid 조건을 색인에 넘기면 후보마다 MATCH 식을 다시 읽어 긴 질의가 열 배 느리다.
        stmt = sa.text("SELECT rowid FROM memory_revision_fts WHERE memory_revision_fts MATCH :term AND +rowid IN :rows")
        stmt = stmt.bindparams(sa.bindparam("rows", expanding=True))
        rowids = [row.fts_rowid for row in rows.values()]

        def hits(forms: set[str]) -> set[int]:
            return set(c.execute(stmt, {"rows": rowids, "term": korean.match(forms)}).scalars())

        covered = dict.fromkeys(rowids, 0)
        exactly = dict.fromkeys(rowids, 0)
        for exact, forms in terms:
            found = hits(forms)
            for rowid in found:
                covered[rowid] += 1
            for rowid in (hits(exact) if found and forms != exact else found):
                exactly[rowid] += 1

        # 동점은 각 검색의 BM25 순서대로 둔다.
        return sorted(rows.values(), key=lambda row: (-covered[row.fts_rowid], -exactly[row.fts_rowid]))[:limit]

    def _vector_join(self) -> tuple[sa.ColumnElement, Optional[str]]:
        """벡터를 잇는 조건 — 지금 판의 본문에서, 지금 제공자로 지은 줄만 비교한다. 지문 · 본문 해시가 비어 있는 줄은 옛 줄이다(이어받는다, 0005). 끝점을 바꾸거나 본문을 고치면 그 벡터는 없는 것이다(PRD §5.1)."""
        sel = self.selection()
        model = sel.model if sel.embedder is not None else getattr(self.embedder(), "model", None)
        fingerprint = embeddings.fingerprint(sel)
        return sa.and_(V.c.memory_id == E.c.id, V.c.model == model, sa.or_(V.c.body_hash == R.c.body_hash, V.c.body_hash.is_(None)),
                       sa.or_(V.c.fingerprint == fingerprint, V.c.fingerprint.is_(None))), model

    def _semantic(self, c: sa.Connection, where: list, vec: list[float], limit: int) -> list[sa.Row]:
        joined, _model = self._vector_join()
        if c.dialect.name == "sqlite":
            return self._semantic_scan(c, where, vec, limit, joined)
        self._scan_settings(c)
        dist = _distance(vec)
        return c.execute(sa.select(*_ROW).select_from(_VIEW.join(V, joined))
                         .where(*where, _same_dim(vec)).order_by(dist).limit(limit)).all()

    @staticmethod
    def _semantic_scan(c: sa.Connection, where: list, vec: list[float], limit: int, joined: sa.ColumnElement) -> list[sa.Row]:
        """SQLite 의 의미 검색 — 거른 범위의 그 모델 · 그 차원 벡터를 읽어 프로세스 안에서 코사인(길이 1 벡터의 내적)으로 줄 세운다. 색인이
        없어 범위의 벡터 수에 비례한다(벤치의 SQLite 표) — 큰 저장소는 Team 등급의 pgvector(HNSW)가 맞다."""
        query = _unit(vec)
        candidates = _VIEW.join(V, joined)
        rows = c.execute(sa.select(E.c.id, R.c.revision_id, V.c.embedding).select_from(candidates)
                         .where(*where, V.c.dim == len(vec)))
        # 동점은 논리 id 순, 같은 항목의 여러 판은 종전처럼 입력 순이다.
        scored = ((-math.fsum(map(operator.mul, query, _blob_vector(blob))), mid, revision)
                  for mid, revision, blob in rows)
        winners = heapq.nsmallest(limit, scored, key=operator.itemgetter(0, 1))
        if not winners:
            return []
        # 같은 읽기 트랜잭션에서 선택한 판만 가져온다. IN 의 반환 순서는 순위와 무관하다.
        ids = [revision for _, _, revision in winners]
        details = c.execute(sa.select(*_ROW, V.c.embedding.label("memory_vector")).select_from(candidates)
                            .where(R.c.revision_id.in_(ids)))
        by_revision = {row.revision_id: row for row in details}
        return [by_revision[revision] for revision in ids]

    def _scan_settings(self, c: sa.Connection) -> None:
        """HNSW 로 거른 질의(범위 · 과제 · 에이전트)가 상한보다 적게 돌려주지 않게 — pgvector 0.8 의 iterative scan(정확한 순서).
        0.8 전의 pgvector 는 그 설정을 모른다(설정하면 트랜잭션이 깨진다) — 판을 보고 건다."""
        url = str(c.engine.url)
        if self._ext_version[0] != url:
            ver = c.execute(sa.text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar() or "0"
            self._ext_version = (url, tuple(int(x) for x in re.findall(r"\d+", ver)[:2]) >= (0, 8))
        if self._ext_version[1]:
            c.execute(sa.text("SET LOCAL hnsw.iterative_scan = strict_order"))
            c.execute(sa.text(f"SET LOCAL hnsw.ef_search = {max(40, CANDIDATES * 2)}"))

    def _ensure_vector_index(self, eng: sa.Engine, dim: int) -> None:
        """그 차원의 부분 HNSW 색인(코사인) — 그 차원의 첫 벡터가 들어온 뒤 한 번. pgvector 는 한 열의 차원이 섞이면 식 · 부분 색인으로
        차원마다 따로 색인하라고 적는다(README). HNSW 의 상한(2000차원)을 넘는 모델은 색인 없이 정확한 KNN 으로 돈다."""
        key = (str(eng.url), dim)
        if eng.dialect.name != "postgresql" or key in self._indexed or not 0 < dim <= HNSW_MAX_DIM:
            return                                  # SQLite 는 색인 없이 프로세스 안에서 잰다(`_semantic_scan`)
        name = f"ix_memory_vectors_hnsw_{int(dim)}"
        try:
            with eng.begin() as c:
                if c.execute(sa.text("SELECT 1 FROM pg_indexes WHERE indexname = :n"), {"n": name}).first() is None:
                    c.execute(sa.text(f"CREATE INDEX IF NOT EXISTS {name} ON memory_vectors USING hnsw "
                                      f"((embedding::vector({int(dim)})) vector_cosine_ops) WHERE dim = {int(dim)}"))
            self._indexed.add(key)
        except sa.exc.DBAPIError as exc:          # 동시에 만든 쪽이 이겼거나 권한이 없다 — 정확한 KNN 으로 계속 돈다
            _log.warning("memory vector index for %s dimensions skipped: %s", dim, type(exc).__name__)

    # ── 꾸러미 ──────────────────────────────────────────────────────
    @_db_errors
    def pack(self, caller: Caller, *, query: str = "", limit: int = 12, budget: int = 4000,
             render: Optional[Callable[[dict[str, Any]], str]] = None, mark_used: bool = True,
             bound: Optional[float] = None) -> Pack:
        """세션 시작에 실을 항목(#37 §8.5) — 호출자가 읽을 수 있는 범위의 확정 · 후보(기한이 지난 후보는 빼고). 확정이 먼저, 그다음 점수
        (관련도 · 최근성 · 중요도 · support) 순. 예산(`budget` 글자, `render` 가 잰 줄의 길이)을 넘으면 낮은 순위부터 **항목째** 빼고 뺀
        수를 적는다(D123 · D157 Q8). 쇠퇴를 먼저 돌린다(P1-1).

        `mark_used` 면 실린 항목의 `last_used_at` 을 오늘로 한다 — 쓰이는 후보는 쇠퇴하지 않는다. 꾸러미를 바로 돌려주는 REST · MCP 초기화는
        그렇게 하고, 러너는 False 로 고른 뒤 실제로 프롬프트에 실은 항목만 `mark_used()` 로 적는다 — 시간 초과로 버린 꾸러미가 나중에 사용
        시각을 바꾸지 않게(교차 검토 3차 P2-1). `bound` 는 문장 · 잠금 대기의 상한(초, `_deadline`)이다."""
        eng = self.engine(bound=bound)
        self.maybe_decay(bound=bound)
        now = self.now()
        q = SearchQuery(query=query, statuses=["inferred", "confirmed"], mode="hybrid", limit=CANDIDATES)      # 후보도 늘 싣는다 — 확정만 싣는 설정은 없다(D616)
        text = query.strip()
        # 공유 자리의 세션 시작 질의(러너는 run 의 원 질문 앞 2000자를 넘긴다)는 주인의 임베딩 끝점으로 보내지 않는다(D599) — 키워드로만 고른다
        vec = self._query_vector(eng, text, required=False, bound=bound)[0] if text and not self._keyword_only(caller) else None
        with eng.connect() as c:
            self._deadline(c, bound)
            where = self._filters(caller, q, now, eng.dialect.name)
            relevance: dict[str, float] = {}
            rows: dict[str, sa.Row] = {}
            if text:
                lists = [self._keyword_recall(c, where, text, CANDIDATES)]
                if vec is not None:
                    lists.append(self._semantic(c, where, vec, CANDIDATES))
                fused = _fuse(lists)
                if fused:
                    fused = self._graph_expand(c, where, fused, CANDIDATES)
                top = fused[0][1] if fused else 0.0
                relevance = {r.id: (s / top if top else 0.0) for r, s in fused}
                rows = {r.id: r for r, _ in fused}
            for r in c.execute(sa.select(*_ROW).select_from(_VIEW).where(*where).order_by(E.c.updated_at.desc()).limit(CANDIDATES)).all():
                rows.setdefault(r.id, r)
            locked_names, locked_more = locks.names(c, caller, terms=_plain_terms(text)[0] if text else ())

        def score(r: sa.Row) -> float:
            hours = max(0.0, (now - _aware(r.last_used_at or r.updated_at)).total_seconds() / 3600)
            recency = RECENCY_PER_HOUR ** hours
            support = min(1.0, (int(r.support) - 1) / (SUPPORTED - 1)) if SUPPORTED > 1 else 0.0
            return 0.5 * relevance.get(r.id, 0.0) + 0.25 * recency + 0.15 * float(r.importance) + 0.1 * support

        ranked = sorted(rows.values(), key=lambda r: (r.status != "confirmed", -score(r), r.id))
        pack = Pack(locked=locked_names, locked_more=locked_more)
        used = 0
        team_candidates = 0
        for r in ranked:
            # 사람이 확정하지 않은 후보 가운데 지시를 뒤집으려는 글꼴은 자동 주입에서 뺀다 — 검색 · 읽기에는 그대로 보인다(PRD §9.2). 수는 빠진 수에 든다
            if r.status == "inferred" and injection_suspect(r.body):
                pack.dropped += 1
                pack.suspect += 1
                continue
            entry = self._entry(r, now)
            size = len(render(entry)) if render else len(r.body)
            team_candidate = r.scope not in CORE_SCOPES and r.status == "inferred"
            if len(pack.items) >= limit or used + size > budget or (team_candidate and team_candidates >= TEAM_CANDIDATES):
                pack.dropped += 1
                continue
            pack.items.append(PackItem(entry, round(score(r), 4)))
            used += size
            team_candidates += team_candidate
        if pack.items and mark_used:
            self.mark_used(pack.ids, bound=bound, session_id=caller.session_id)
        return pack

    @_db_errors
    def mark_used(self, ids: list[str], *, bound: Optional[float] = None, session_id: Optional[str] = None) -> int:
        """꾸러미를 실제로 실은 쪽이 부른다 — 그 항목의 사용 시각을 오늘로(쓰이는 후보는 쇠퇴하지 않는다), 세션이 주어지면 그 세션이 받은
        항목으로 기록한다(`note_injected`). 바뀐 행 수."""
        ids = [i for i in ids if valid_id(i)]
        if not ids:
            return 0
        self.note_injected(session_id, ids)
        eng = self.engine()
        now = self.now()
        with memdb.writing(eng).begin() as c:
            self._deadline(c, bound)
            return c.execute(sa.update(E).where(E.c.id.in_(ids), E.c.purged_at.is_(None))
                             .values(last_used_at=now)).rowcount or 0

    def note_found(self, caller: Caller, q: SearchQuery, found: dict[str, Any]) -> None:
        """에이전트에게 내준 검색 결과 가운데 본문이 통째로 보인 항목만 쓰인 것으로 적는다(D908, D770 개정).
        짧은 기억(`brief.shown_whole`)은 찾은 줄에 글이 전부 실려 열 필요가 없으므로 쓰인 것으로 세고, 긴 기억이
        대목만 스친 것은 실제로 열었을 때(`read`)만 센다. 찾는 말이 없는 목록과 과거 시점의 조회는 적지 않는다.
        이미 있는 행의 `last_used_at` 은 지우거나 되돌리지 않으므로 이 변경만으로 한꺼번에 쇠퇴하지 않는다.
        적지 못해도 검색의 답은 그대로다."""
        if not caller.is_agent or not (q.query or "").strip() or q.as_of or q.known_at:
            return
        from backend.memory import brief

        whole = [row["id"] for row in found.get("results") or [] if brief.shown_whole(row.get("body"))]
        if not whole:
            return
        try:
            self.mark_used(whole, bound=MARK_SECONDS, session_id=caller.session_id)
        except Exception as exc:  # noqa: BLE001 — 사용 표시는 선택 기능이다
            _log.info("memory: a search could not mark what it returned as used (%s)", type(exc).__name__)

    # ── 벡터 채우기 ──────────────────────────────────────────────────
    @_db_errors
    def backfill(self, *, limit: int = BACKFILL_BATCH, bound: Optional[float] = None) -> dict[str, Any]:
        """제공자를 켠 뒤 지금 모델 · 지금 본문의 벡터가 없는 판을 채운다(U9 — 나중에 켜면 저절로). 한 차례는 두 걸음이다 — 빠진 판의 작업을 내고(`jobs.register_missing`), 맡아서 부르고 쓴다(`jobs.run_once`).
        한 번에 `limit` 개, 최근 것부터. 끝점이 실패하면 작업이 남아 다음 차례에 다시 돈다. 결과의 `more` 가 참이면 남은 것이 있다. 하나도 못 채운 차례는 남은 것이 있어도 쉰다 — 끝점이 어떤 항목에 늘 못 쓸 벡터를 줄 때 서버가
        그 항목을 쉬지 않고 다시 부르지 않게."""
        sel = self.selection()
        if sel.embedder is None:
            return {"embedded": 0, "more": False, "reason": self._semantic_reason(False, sel)}
        model = sel.embedder.model
        eng = self.engine(bound=bound)
        count = max(1, int(limit))
        with memdb.writing(eng).begin() as c:
            self._deadline(c, bound)
            if not self.vectors_ready(c):
                return {"embedded": 0, "more": False, "reason": PGVECTOR_MISSING}
            jobs.register_missing(c, fingerprint=embeddings.fingerprint(sel), model=model, now=self.now(), limit=count)
        done = jobs.run_once(self, limit=count)
        out: dict[str, Any] = {"embedded": done["embedded"], "more": done["embedded"] > 0 and done["claimed"] >= count, "model": model}
        if done.get("reason"):
            out["reason"] = done["reason"]
        return out

    # ── 작업 ────────────────────────────────────────────────────────
    @_db_errors
    def jobs_listing(self, caller: Caller, *, state: Optional[str] = None, input_memory_id: Optional[str] = None, limit: int = 20) -> dict[str, Any]:
        """전송 원장 읽기 — 지금은 주인만이다. 작업은 주인의 제공자로 주인의 기억을 보낸 기록이라 다른 호출자의 범위가 없다."""
        _owner_only(caller)
        if state is not None and state not in jobs.ALL_STATES:
            raise MemoryInvalid("state must be one of " + ", ".join(jobs.ALL_STATES))
        if input_memory_id is not None and not valid_id(input_memory_id):
            raise MemoryInvalid("Memory ids look like mem_ followed by 32 hex characters")
        with self.engine().connect() as c:
            rows = jobs.listing(c, state=state, input_memory_id=input_memory_id, limit=max(1, min(int(limit), SEARCH_LIMIT_MAX)))
            return {"jobs": [jobs._row(r) | {"created_at": _iso(r.created_at), "updated_at": _iso(r.updated_at)} for r in rows]}

    @_db_errors
    def job_detail(self, caller: Caller, job_id: str) -> dict[str, Any]:
        _owner_only(caller)
        with self.engine().connect() as c:
            out = jobs.detail(c, job_id)
        if out is None:
            raise MemoryNotFound("No job with that id")
        for attempt in out["attempts_detail"]:
            attempt["started_at"], attempt["ended_at"] = _iso(attempt["started_at"]), _iso(attempt["ended_at"])
        return out

    # ── 쇠퇴 ────────────────────────────────────────────────────────
    def maybe_decay(self, *, bound: Optional[float] = None) -> None:
        """한 시간에 한 번의 전체 쇠퇴. `bound` 를 주면 그 트랜잭션에도 문장 · 잠금 상한을 건다 — 러너의 꾸러미가 행 잠금에 막힌 쇠퇴 UPDATE
        뒤에서 연결을 오래 쥐지 않게(교차 검토 4차 P1-1). 상한에 걸리면 이번 쇠퇴는 롤백되고 다음 차례에 다시 돈다."""
        if self._decay_every <= 0:
            return
        with self._decay_lock:
            if time.monotonic() - self._decay_at < self._decay_every:
                return
            self._decay_at = time.monotonic()
        try:
            self.decay(bound=bound)
        except Exception as exc:  # noqa: BLE001 — 쇠퇴의 실패가 쓰기 · 검색을 깨지 않는다
            _log.warning("memory decay skipped: %s", exc)

    @_db_errors
    def decay(self, *, now: Optional[datetime] = None,
              closed_tasks: Optional[dict[str, datetime]] = None, bound: Optional[float] = None) -> dict[str, int]:
        """#37 §8.4 의 쇠퇴 — 추적만이고 사람을 기다리지 않는다. 후보는 30일(서로 다른 세션 셋 이상이 썼으면 90일) 동안 쓰이지
        않으면 폐기, 닫힌 Inbox 과제의 후보는 닫히고 14일 뒤 폐기, 폐기 30일 뒤 본문을 지운다(묘비 — 행과 출처는 남는다). 확정은 저절로
        폐기되지 않는다(180일 안 쓰이면 화면의 `stale` 표지만). 암묵 과제(run: · chat:)의 닫힘은 아직 재지 않는다 — 일반 후보 규칙만.
        UPDATE 는 같은 행을 잠그는 합치기 · 상태 바꿈과 Read Committed 재평가로 경합한다 — 새 판의 조건이 거짓이면 건드리지 않는다."""
        eng = self.engine()
        now = _aware(now) or self.now()
        if closed_tasks is None:
            state = self.closed_tasks()
            closed_tasks = state.closed if state is not None else {}   # 모르면 닫힌 Task 규칙은 이번에 건너뛴다
        out = {"retired": 0, "task_closed": 0, "purged": 0}
        with memdb.writing(eng).begin() as c:
            self._deadline(c, bound)
            # 판을 닫고 더하므로 행마다 돈다 — 잠근 행의 새 판을 다시 잰다(Read Committed 의 재평가). 바뀌지 않은 차례는 아무것도 쓰지 않는다(PRD §5.1)
            oldest = sa.func.coalesce(E.c.last_used_at, E.c.created_at)
            late = self._not_confirmed_since(c, c.execute(
                sa.select(*_HEAD).where(_expired(now)).order_by(oldest, E.c.created_at, E.c.id).limit(DECAY_BATCH).with_for_update()
            ).all())
            for row in late:
                self._retire(c, row, now, "decay")
            out["retired"] = len(late)
            closed = [t for t, at in (closed_tasks or {}).items() if _aware(at) < now - DECAY_TASK_CLOSED]
            if closed:
                ended = self._not_confirmed_since(c, c.execute(sa.select(*_HEAD).where(E.c.status == "inferred", ~_has_person_confirmed_revision(), E.c.scope == "task", E.c.task_id.in_(closed)).limit(DECAY_BATCH).with_for_update()).all())
                for row in ended:
                    self._retire(c, row, now, "task_closed")
                out["task_closed"] = len(ended)
            # 묘비 — 지운 행만 돌려받아 그 판 · 벡터를 지운다(되살리기와 경합해도 되살린 행은 남는다). 옛 해시도 남기지 않는다(PRD §11-3)
            gone = [r[0] for r in c.execute(sa.update(E).where(
                E.c.status == "retired", E.c.purged_at.is_(None), E.c.retired_at < now - PURGE_RETIRED
            ).values(body="", body_hash="", tags=[], purged_at=now, updated_at=now, version=E.c.version + 1).returning(E.c.id))]
            out["purged"] = len(gone)
            revisions.purge(c, gone)
            if gone:
                # 묘비에 닿는 링크(D716) — 행은 남아 외래 키가 지우지 않는다. 본문이 지워진 항목은 그래프에서도 빠진다
                c.execute(sa.delete(L).where(sa.or_(L.c.source_id.in_(gone), L.c.target_id.in_(gone))))
            c.execute(sa.delete(Q).where(Q.c.created_at < now - REQUEST_KEEP))
            locks.prune(c, now, gone)
            if gone and self.vectors_ready(c):
                c.execute(sa.delete(V).where(V.c.memory_id.in_(gone)))
        return out

    @_db_errors
    def retire_least_used(self, where: Sequence[sa.ColumnElement], count: int) -> int:
        """조건에 맞는 후보를 오래 쓰이지 않은 것부터 `count` 개까지 폐기한다 — 자리가 찬 자동 기억의 교대다(`capture._keep`). 사람이 확정한 판이 살아 있는 항목은 남긴다. 폐기한 수."""
        now = self.now()
        with memdb.writing(self.engine()).begin() as c:
            oldest = sa.func.coalesce(E.c.last_used_at, E.c.created_at)
            rows = c.execute(sa.select(*_HEAD).where(*where, E.c.status == "inferred", ~_has_person_confirmed_revision())
                             .order_by(oldest, E.c.created_at, E.c.id).limit(count).with_for_update()).all()
            rows = self._not_confirmed_since(c, rows)
            for row in rows:
                self._retire(c, row, now, "decay")
        return len(rows)

    # ── 꼴 · 감사 ──────────────────────────────────────────────────
    @staticmethod
    def _demote_superseded(c: sa.Connection, caller: Caller, scored: list[tuple[Any, Optional[float]]]) -> list[tuple[Any, Optional[float]]]:
        """다른 살아 있는 기억에 의해 대신(`supersedes`)된 항목은 찾기의 답에서 새것 뒤로 내린다(삭제는 하지 않는다)."""
        ids = [r.id for r, _ in scored]
        superseded = {r.id for r, _ in scored if getattr(r, "retired_reason", None) == "superseded"}
        links = c.execute(
            sa.select(L.c.source_id, L.c.target_id).where(L.c.relation == "supersedes", L.c.target_id.in_(ids))
        ).all()
        if links:
            sources = sorted({row.source_id for row in links})
            live_sources = c.execute(
                sa.select(*_HEAD).where(E.c.id.in_(sources), E.c.status != "retired", E.c.purged_at.is_(None))
            ).all()
            can_read = policy.row_reader(caller)
            visible_sources = set()
            for row in live_sources:
                try:
                    if can_read(row):
                        visible_sources.add(row.id)
                except Exception:  # noqa: BLE001 - 읽을 수 없는 출처는 없는 것으로 본다
                    continue
            for row in links:
                if row.source_id in visible_sources:
                    superseded.add(row.target_id)
        if not superseded:
            return scored
        return [item for item in scored if item[0].id not in superseded] + [item for item in scored if item[0].id in superseded]

    @staticmethod
    def _entry(r: sa.Row, now: datetime, *, score: Optional[float] = None,
               sources: Optional[list[sa.Row]] = None) -> dict[str, Any]:
        used = _aware(r.last_used_at or r.updated_at)
        cat = category_of(r.tags)
        out: dict[str, Any] = {
            "id": r.id, "scope": r.scope, "kind": r.kind, "status": r.status,
            "body": None if r.purged_at else r.body, "tags": list(r.tags or []), "importance": float(r.importance),
            "support": int(r.support), "task_id": r.task_id, "owner_id": r.owner_id,
            "provenance": {"origin": r.origin, "agent": r.by_agent, "person": r.by_user, "connection": r.connection,
                           "task_id": r.task_id, "session_id": r.session_id, "run_id": r.run_id,
                           "created_at": _iso(r.created_at)},
            "version": int(r.version), "created_at": _iso(r.created_at), "updated_at": _iso(r.updated_at),
            "last_used_at": _iso(r.last_used_at),
            "stale": bool(r.status == "confirmed" and used is not None and now - used > STALE_CONFIRMED),
            "revision_id": r.revision_id, "valid_from": _iso_exact(r.valid_from), "valid_to": _iso_exact(r.valid_to), "recorded_at": _iso_exact(r.recorded_at),
            "temporal_origin": r.temporal_origin,
        }
        if cat is not None:
            out["category"] = cat
        if getattr(r, "not_current", False):
            out["current"] = False
        if policy.locked(r):
            out["locked"] = {"name": r.locked_name, "at": _iso(r.locked_at), "by": r.locked_by}
        if r.status == "retired":
            out["retired_at"], out["retired_reason"] = _iso(r.retired_at), r.retired_reason
        if r.owner_agent_id:
            out["owner_agent_id"] = r.owner_agent_id
        if r.workspace_id:
            out["workspace_id"] = r.workspace_id
        if r.org_id:
            out["org_id"] = r.org_id
        if score is not None:
            out["score"] = round(float(score), 6)
        if sources is not None:
            out["sources"] = [{"origin": s.origin, "agent": s.by_agent, "person": s.by_user,
                               "connection": s.connection, "task_id": s.task_id, "session_id": s.session_id,
                               "run_id": s.run_id, "created_at": _iso(s.created_at)} for s in sources]
        return out

    @staticmethod
    def _audit(kind: str, caller: Caller, result: dict[str, Any], *, summary: str, agent: Optional[str] = None, run_id: Optional[str] = None) -> None:
        """추적만(D165) — 원장에 남기고 아무것도 기다리지 않는다. 본문은 싣지 않는다(#37 §8.4). `agent` · `run_id` 는 사람이 한 일이 가리키는 에이전트다(잠근 기억의 요청에 답할 때, D785)."""
        audit.record(kind, summary, actor=caller.actor() if caller.is_agent else None,
                     detail={k: result.get(k) for k in ("id", "scope", "status", "merged", "support", "owner_agent_id",
                                                        "workspace_id", "org_id", "version", "revision_id", "source_memory_id")
                             if k in result},
                     agent=agent or (caller.agent_id if caller.is_agent else None), task_id=result.get("task_id"),
                     run_id=run_id or caller.run_id, connection=caller.connection)


def _agent_key(owner_agent_id: Optional[str]) -> dict[str, str]:
    """에이전트 범위의 소유 식별자 — 값이 있을 때만 응답과 감사에 싣는다(개인 · 과제 기억의 응답 꼴은 그대로다)."""
    return {"owner_agent_id": owner_agent_id} if owner_agent_id else {}


def _team_keys(workspace_id: Optional[str], org_id: Optional[str]) -> dict[str, str]:
    """공유 범위의 열쇠 칸 — 값이 있을 때만 응답과 감사에 싣는다(개인 · 과제 기억의 응답 꼴은 그대로다). 감사에는 id 만 간다(이름 · 메일은 없다)."""
    return {**({"workspace_id": workspace_id} if workspace_id else {}), **({"org_id": org_id} if org_id else {})}


def _owner_only(caller: Caller) -> None:
    if not caller.is_owner:
        raise MemoryDenied("Only the owner can read the memory job ledger")


def _check_writable(caller: Caller) -> None:
    """읽기만 허락받은 호출자(plan 권한 노드의 기억 열쇠)의 쓰기 · 잊기 · 상태 바꿈을 거절한다 — 표면(`api.caller_for`)이 먼저 막고 여기가
    두 번째 겹이다(D175, 2026-10-13 결정)."""
    if caller.read_only:
        raise MemoryDenied(READ_ONLY)


def _fuse(lists: list[list[sa.Row]]) -> list[tuple[sa.Row, float]]:
    """Reciprocal Rank Fusion — 목록마다 1/(k + 순위)를 더한다(순위는 1부터). 목록이 하나면 그 순서 그대로다."""
    scores: dict[str, float] = {}
    rows: dict[str, sa.Row] = {}
    for rows_ in lists:
        for rank, r in enumerate(rows_, start=1):
            scores[r.id] = scores.get(r.id, 0.0) + 1.0 / (RRF_K + rank)
            rows.setdefault(r.id, r)
    return sorted(((rows[i], s) for i, s in scores.items()), key=lambda x: (-x[1], x[0].id))


def _closed_inbox_tasks() -> tuple[dict[str, datetime], set[str]]:
    """(끝난 Inbox Task → 닫힌 때(마지막으로 고친 시각), 읽지 못한 Task 파일의 id). Inbox 폴더가 없으면(새 설치) 빈 표이고, 폴더 자체를
    못 읽으면 예외로 올린다 — 빈 표와 구분해야 `MemoryStore.closed_tasks` 가 마지막으로 읽은 표를 지킨다(교차 검토 3차 P2-2).

    `tasks.list_tasks` 를 쓰지 않는다 — 그것은 파일 하나의 읽기 오류를 조용히 건너뛰어, 닫힌 Task 의 파일을 한 번 못 읽으면 그 종료 정보가
    사라졌다(4차 P2-3). 여기서는 파일 단위로 읽고, 못 읽은 Task 는 따로 돌려줘 이전 값을 지키게 한다."""
    from backend import task_files, tasks

    docs, unreadable = task_files.shared(tasks.tasks_dir())       # 새 설치는 비어 있고, 열거하지 못하면 OSError 가 그대로 올라간다(교차 검토 5차 P2-1)

    # root Task 계보 단위로 종료 시각을 계산한다 — 후속 자식 Task 가 살아 있는 동안 root Task 의 공유 컨텍스트가 조기 쇠퇴하지 않는다.
    from backend.memory import task_access

    lineages: dict[str, list[dict[str, Any]]] = {}
    for tid, doc in docs.items():
        rid = task_access._root_in_map(tid, docs)
        if rid is None:
            unreadable.add(tid)
        else:
            lineages.setdefault(rid, []).append(doc)

    closed: dict[str, datetime] = {}
    closed_statuses = {*tasks.TERMINAL, "rejected", "withdrawn"}
    for members in lineages.values():
        if any(m.get("status") not in closed_statuses for m in members):
            continue
        stamps: list[datetime] = []
        bad_stamp = False
        for m in members:
            raw_at = m.get("updated_at")
            if not raw_at:
                continue
            try:
                stamps.append(datetime.fromisoformat(str(raw_at).replace("Z", "+00:00")))
            except ValueError:
                unreadable.add(str(m["id"]))
                bad_stamp = True
        if bad_stamp or not stamps:
            continue
        latest = max(stamps)
        for m in members:
            closed[str(m["id"])] = latest
    return closed, unreadable


_store: Optional[MemoryStore] = None
_store_lock = threading.Lock()


def default_store() -> MemoryStore:
    """서버 · CLI · 러너가 함께 쓰는 저장소 하나(시험은 자기 저장소를 만든다)."""
    global _store
    with _store_lock:
        if _store is None:
            _store = MemoryStore()
        return _store
