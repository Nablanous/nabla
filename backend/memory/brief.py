"""기억을 짧게 알리는 글(D794) — 기억의 글은 에이전트가 골라 연 것만 모델 회사로 간다.

**세션을 시작할 때(`shelf` → `note`).** 글을 싣지 않는다. 무엇이 몇 개 있고, 사람이 방금 쓴 낱말 가운데 무엇이 거기에 나오는지만 말한다. 그 낱말은 사람이 지금 그 회사로 보내는 말이라 새로 나가는
것이 없다. 제목도 꼬리표도 싣지 않는다 — 짧은 기억은 제목이 곧 글이고, 꼬리표는 그 글에서 나온 말이다.

**찾았을 때(`listed`).** 기억마다 한 줄이다. 긴 기억은 찾은 말이 든 대목만 보이고, 전체는 에이전트가 그 id 로 연다.

세는 일은 기억의 데이터베이스가 한다. 모델도 임베딩 끝점도 부르지 않는다.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

import sqlalchemy as sa

from backend.db import memory_entries as E
from backend.db import memory_revisions as R
from backend.memory import contexts, korean, locks
from backend.memory.models import Caller, SearchQuery
from backend.memory.store import _TS_CONFIG, _VIEW, _db_errors, _plain_terms, _words

WORDS_READ = 64                    # 세어 볼 낱말의 수 — 첫 말의 앞 2,000자면 넉넉하다
WORDS_SAID = 8                     # 말해 줄 낱말의 수
FEW = 8                            # 기억이 이보다 많을 때만, 셋 가운데 하나 넘게 나오는 낱말은 고르는 데 쓸모가 없어 뺀다
WHOLE = 200                        # 이보다 짧은 기억은 찾은 자리에 그대로 보인다
EXCERPT = 160

#: 일을 시킬 때 어디에나 쓰는 말 — 기억에 나와도 무엇을 찾을지 알려 주지 않는다
_ASKING = frozenset("""
please help make need want let get use like would could also add fix change update check look show tell know think try thing way work file code
확인 진행 수정 추가 변경 작업 문제 부탁 정리 관련 부분 필요 방법 사용 이번 지난 오늘 내일 어제 파일 코드
""".split())
_SPACE = re.compile(r"\s+")
_PIECE = re.compile(r"(?<=[.!?。！？])\s+|\n+")
#: 자리 → 에이전트에게 하는 말. 이 순서로 말한다
_PLACES = {"project": "about this project", "team": "of this team", "task": "about this task", "organization": "of the user's organization",
           "personal": "about the user", "agent": "that only you read"}


@dataclass(frozen=True)
class Shelf:
    """한 호출자가 찾을 수 있는 기억 — 자리마다의 수, 거기에 나오는 사람의 낱말(드문 것부터), 사람이 잠근 기억의 수."""
    places: dict[str, int] = field(default_factory=dict)
    words: tuple[str, ...] = ()
    locked: int = 0


def _asked(text: str) -> dict[str, tuple[set[str], set[str]]]:
    """사람이 쓴 낱말의 몸통 → (적은 그대로, 함께 찾을 꼴들). 따옴표 · 빼기 · OR 는 여기서 찾기의 문법이 아니라 글이다."""
    found = korean.by_stem(_words(text))
    kept = [(word, forms) for word, forms in found.items()
            if word not in _ASKING and not word.isdigit() and (len(word) > 1 or korean.written(word))]
    return dict(kept[:WORDS_READ])


def _place(scope: str, task_id: Optional[str]) -> str:
    if scope == "task":
        key = task_id or ""
        return "project" if key.startswith(contexts.PROJECT) else "team" if key.startswith(contexts.TEAM) else "task"
    return "organization" if scope in ("workspace", "org") else scope


@_db_errors
def shelf(store: Any, caller: Caller, text: str, *, bound: Optional[float] = None) -> Shelf:
    """이 호출자가 찾으면 나올 기억의 수와, `text` 의 낱말 가운데 거기에 나오는 것 — 찾기와 같은 조건(`MemoryStore._filters`)으로 센다."""
    eng = store.engine(bound=bound)
    store.maybe_decay(bound=bound)
    now, asked = store.now(), _asked(text)
    with eng.connect() as c:
        store._deadline(c, bound)
        where = store._filters(caller, SearchQuery(mode="keyword"), now, eng.dialect.name)
        places: Counter[str] = Counter()
        for scope, task_id, count in c.execute(sa.select(E.c.scope, E.c.task_id, sa.func.count(sa.distinct(E.c.id))).select_from(_VIEW)
                                               .where(*where).group_by(E.c.scope, E.c.task_id)):
            places[_place(scope, task_id)] += count
        found = _holding(c, where, asked) if places and asked else {word: set() for word in asked}
        terms = [korean.plain(forms) for _exact, forms in asked.values()]
        names, more = locks.names(c, caller, terms=terms)
    for (word, ids), forms in zip(found.items(), terms):
        ids |= {row["id"] for row in names if locks._counter([forms])(row["name"])}
    total = sum(places.values())
    telling = [word for word, ids in found.items() if ids and (total <= FEW or len(ids) * 3 <= total)]
    return Shelf(dict(places), tuple(sorted(telling, key=lambda word: len(found[word]))[:WORDS_SAID]), len(names) + more)


def _holding(c: sa.Connection, where: list, asked: dict[str, tuple[set[str], set[str]]]) -> dict[str, set[str]]:
    """낱말마다 그 낱말이 든 기억의 id — 닿는 기억 안에서만 센다."""
    if c.dialect.name == "sqlite":
        fts = sa.table("memory_revision_fts", sa.column("revision_id"), sa.column("rowid"))
        every = korean.match(set().union(*(forms for _exact, forms in asked.values())))
        reach = {rowid: mid for rowid, mid in c.execute(
            sa.select(fts.c.rowid, E.c.id).select_from(_VIEW.join(fts, fts.c.revision_id == R.c.revision_id))
            .where(*where, sa.literal_column("memory_revision_fts").op("MATCH")(every)))}
        one = sa.text("SELECT rowid FROM memory_revision_fts WHERE memory_revision_fts MATCH :term")
        return {word: {reach[rowid] for rowid in c.execute(one, {"term": korean.match(forms)}).scalars() if rowid in reach}
                for word, (_exact, forms) in asked.items()} if reach else {word: set() for word in asked}
    # PostgreSQL 은 한국어를 낱말 그대로만 맞춘다 — 적은 꼴과 몸통으로 묻는다
    hits = [R.c.search_tsv.op("@@")(sa.func.websearch_to_tsquery(_TS_CONFIG, " or ".join(sorted({word, *exact}))))
            for word, (exact, _forms) in asked.items()]
    rows = c.execute(sa.select(E.c.id, *(hit.label(f"word_{n}") for n, hit in enumerate(hits))).select_from(_VIEW).where(*where, sa.or_(*hits))).all()
    return {word: {row[0] for row in rows if row[n + 1]} for n, word in enumerate(asked)}


def start(store: Any, caller: Caller, text: str, *, search: str, read: str, notes_tool: str, words_in: str = "the message below",
          bound: Optional[float] = None) -> tuple[str, list[dict[str, Any]]]:
    """(세션을 시작할 때 할 말 — 할 말이 없으면 빈 글, 그 말이 세어 준 에이전트의 작업 메모). 메모의 글은 부르는 쪽도 싣지 않는다."""
    from backend.memory import core

    found = shelf(store, caller, text, bound=bound)
    notes = core.of_session(store, caller)
    return note(found, search=search, read=read, notes=len(notes), notes_tool=notes_tool, words_in=words_in), notes


def note(found: Shelf, *, search: str, read: str, notes: int = 0, notes_tool: str = "", words_in: str = "the message below") -> str:
    """세션을 시작할 때 할 몇 줄 — 기억의 글은 한 자도 없다. 찾을 것이 없으면 빈 글이다. 도구의 이름은 자리마다 다르다(`lock_notes`). `words_in` 은 낱말을 센 글이 어디 있는가다."""
    lines: list[str] = []
    if found.places:
        kept = ", ".join(f"{found.places[place]} {words}" for place, words in _PLACES.items() if found.places.get(place))
        lines.append(f"Nabla keeps memories you can look up: {kept}. None of their text is in this message.")
    if found.words:
        lines.append(f"Words of {words_in} that appear in them: {', '.join(found.words)}. Search for these with {search} before you start.")
    elif found.places:
        lines.append(f"When the work depends on an earlier decision, preference or fact, search with {search}.")
    if found.places:
        lines.append(f"It lists one line per memory. Open only the ones you need with {read}.")
    if notes:
        lines.append(f"You also keep {notes} working {'note' if notes == 1 else 'notes'} of your own. {notes_tool} reads {'it' if notes == 1 else 'them'}.")
    if found.locked:
        lines.append(f"{found.locked} more {'is' if found.locked == 1 else 'are'} locked by a person. {search} gives the names, "
                     f"and {read} asks the person when you give a reason.")
    return "\n".join(lines)


def terms_of(query: str) -> list[set[str]]:
    """찾는 말의 낱말마다 글에서 견줄 앞글자들. 영어는 끝의 -s · -ing · -ed 가 달라도 맞게 조금 짧게 견준다."""
    return [{form[:max(4, len(form) - 3)] if form.isascii() else form for form in forms} for forms in _plain_terms(query)[0]]


def split_title(body: Optional[str]) -> tuple[str, str]:
    """기억 본문 → (제목, 본문). 엔진이 쓴 꼴(`제목\\n\\n본문`)이면 그대로 나누고, 아니면 첫 줄을 제목으로 보이고 본문은 그대로 둔다."""
    text = body if isinstance(body, str) else ""
    head, sep, rest = text.partition("\n\n")
    if sep and head.strip() and "\n" not in head and len(head) <= 200:
        return head.strip(), rest
    first = text.strip().split("\n", 1)[0].strip()
    return (first[:117] + "…" if len(first) > 120 else first), text


def rows(found: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """에이전트의 `memory_search` 에 내줄 줄들 — 긴 기억은 제목과 찾은 말이 든 대목만이다. 그 줄에는 판 번호가 없다: 다 읽지 않은 글을 고쳐 쓰려면 먼저 열어야 한다."""
    terms, out = terms_of(query), []
    for row in found:
        title, body = split_title(row.get("body"))
        shown = listed(title, body, terms)
        out.append(row if shown == body else {**{key: value for key, value in row.items() if key != "version"}, "body": f"{title}\n{shown}"})
    return out


def listed(title: str, body: str, terms: Sequence[set[str]]) -> str:
    """찾은 기억의 본문 자리에 실을 글 — 짧으면 그대로다. 길면 찾은 말이 든 대목(제목에 이미 있으면 뺀다)과 전체를 여는 법이다."""
    if len(body) <= WHOLE:
        return body
    count = locks._counter(terms)
    how = f"Read this entry for all {len(body):,} characters."
    if not terms or count(title) == len(terms):
        return how
    pieces = [_SPACE.sub(" ", piece).strip() for piece in _PIECE.split(body)]
    best = max(pieces, key=count)                                  # 같은 수면 앞의 것이다
    if count(best) <= count(title):
        return how
    return f"{_around(best, terms)} {how}"


def _around(piece: str, terms: Sequence[set[str]]) -> str:
    """긴 문장에서는 처음 맞은 낱말의 둘레만."""
    if len(piece) <= EXCERPT:
        return piece
    found = [hit.start() for words in terms if words and (hit := locks._words(words).search(piece))]
    start = max(0, min(found, default=0) - EXCERPT // 4)
    cut = piece[start:start + EXCERPT].strip()
    return ("…" if start else "") + cut + ("…" if start + EXCERPT < len(piece) else "")
