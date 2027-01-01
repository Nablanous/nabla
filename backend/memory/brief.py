"""기억을 짧게 알리는 글(D794) — 기억의 글은 에이전트가 골라 연 것만 모델 회사로 간다.

**세션을 시작할 때(`shelf` → `note`).** 글을 싣지 않는다. 무엇이 몇 개 있고, 사람이 방금 쓴 낱말 가운데 무엇이 거기에 나오는지만 말한다. 그 낱말은 사람이 지금 그 회사로 보내는 말이라 새로 나가는
것이 없다. 제목도 꼬리표도 싣지 않는다 — 짧은 기억은 제목이 곧 글이고, 꼬리표는 그 글에서 나온 말이다.

**찾았을 때(`listed`).** 기억마다 한 줄이다. 긴 기억은 찾은 말이 든 대목만 보이고, 전체는 에이전트가 그 id 로 연다.

세는 일은 기억의 데이터베이스가 한다. 모델도 임베딩 끝점도 부르지 않는다.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

import sqlalchemy as sa

from backend.db import memory_entries as E
from backend.db import memory_revisions as R
from backend.memory import contexts, kg, korean, locks
from backend.memory.models import Caller, SearchQuery
from backend.memory.store import _STOPWORDS, _TS_CONFIG, _VIEW, _db_errors, _plain_terms, _words

WORDS_READ = 64                    # 세어 볼 낱말의 수 — 첫 말의 앞 2,000자면 넉넉하다
WORDS_SAID = 8                     # 말해 줄 낱말의 수
FEW = 8                            # 기억이 이보다 많을 때만, 셋 가운데 하나 넘게 나오는 낱말은 고르는 데 쓸모가 없어 뺀다
WHOLE = 200                        # 이보다 짧은 기억은 찾은 자리에 그대로 보인다
EXCERPT = 160
TEMPLATE_REPEATS = 2               # 같은 문장이 이만큼 이상의 기억에 되풀이되면 회차마다 반복되는 틀로 본다
TEMPLATE_MIN_WORDS = 4
PROSE_CHECK_MAX = 400              # 본문 대조를 위해 읽어 올 맞은 기억의 상한

#: 일을 시키거나 회차마다 되풀이되는 틀에 쓰는 말 — 기억에 나와도 무엇을 찾을지 알려 주지 않는다
_ASKING = frozenset("""
please help make need want let get use like would could also add fix change update check look show tell know think try thing way work file code
every each round routine schedule scheduled daily hourly weekly periodic status report summary record log logs note notes memory memories
remember recall search read write save list keep follow rule rules guideline guidelines instruction instructions prompt task tasks context
criteria completion step steps first next then before after start finish done end run runs running session sessions thread threads message
messages agent agents team teams project projects output input result results item items entry entries nothing changed changes current latest
recent open closed
확인 진행 수정 추가 변경 작업 문제 부탁 정리 관련 부분 필요 방법 사용 이번 지난 오늘 내일 어제 파일 코드
너는 나는 저는 우리는 그는 당신은 이것은 그것은 저것은 여기는 거기는 모두 항상 매번 매일 매주 계속 먼저 다음 이전 마지막 그대로 반드시 절대
지킨다 지켜 적는다 읽고 고치지 돌린다 보낸다 남긴다 끝내는 맡은 시작 완료 회차 루틴 정기 주기 상태 결과 요약 보고 기록 목록 항목 규칙 지침 조건
맥락 메모리 기억 에이전트 세션 대화 스레드 과제 팀 프로젝트 내용 기준 방식 이유 사항 것을 것이 것은 것도 것만 지키 열린
""".split())
#: 말끝으로 끝난 한국어 낱말(`올려줘` · `없으면` · `하던`) — 무엇을 찾을지가 아니라 무엇을 하라는 말이다. 이름씨도 끝나는 글자(`화면` · `메시지` · `보고`)는 넣지 않는다
_DOING = re.compile("(?:줘|줘서|주고|주며|주면|하고|하면|하게|하던|되게|되면|있게|없게|않게|으면|나면|려면|면서|으며|려고|도록|니까|는데|은데|던데|거나|든지|어서|아서"
                    "|해서|다가|지만|말고|말아|세요|어요|아요|해요|네요|까요|시오|니다|는다|었다|았다|였다|겠다|싶다|었던|았던)$")
_SPACE = re.compile(r"\s+")
_PIECE = re.compile(r"(?<=[.!?。！？])\s+|\n+")
_STATE_BLOCK = re.compile(r"(?im)^(?:지난\s*상태\(자료\)|previous\s+state)\s*[:：]\s*\n```[^\n]*\n[\s\S]*?```")
_INJECTED_SECTION = re.compile(r"(?m)^##\s+(?:Memory|Report of this round|Open delegated tasks|Projects|To-dos of [^\n]+)\b[\s\S]*?(?=^##\s|\Z)")
_TAG_LINE = re.compile(r"(?im)^(?:tags?|태그|꼬리표)\s*[:：][^\n]*$")
_HASH_TAG = re.compile(r"(?<!\w)#[A-Za-z가-힣][A-Za-z0-9가-힣_.-]{0,47}")
_BRIEF_HEADER = re.compile(r"(?im)^(?:관련\s*맥락|완료\s*조건|context|completion\s+criteria)\s*[:：]\s*")
_LEAD_TAG = re.compile(r"(?m)^\s*(?:\[[^\]]{1,80}\]\s*)+")
_FILE_RE = re.compile(
    r"(?<![A-Za-z0-9_@])([A-Za-z0-9_.-]{1,64}\.(?:py|js|jsx|ts|tsx|mjs|cjs|json|ya?ml|toml|md|sql|sqlite|db|css|html|sh|ps1|rs|go|java|kt|cpp|c|h))\b",
    re.IGNORECASE,
)
_VERSION_RE = re.compile(r"^v?\d+\.\d+$", re.IGNORECASE)
_HYPHEN_RE = re.compile(r"(?<![A-Za-z0-9_-])([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+)(?![A-Za-z0-9_-])")
_BACKTICK_RE = re.compile(r"`([A-Za-z0-9가-힣_./:-]{2,64})`")
_CAMEL_RE = re.compile(r"\b(?:[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*|[a-z]+[A-Z][A-Za-z0-9]+)\b")
_PROPER_RE = re.compile(r"(?<!^)(?<![.!?\n]\s)\b([A-Z][a-z]{2,24})\b")
_ACRONYM_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,7}\b")
_SENTENCE_TOKEN = re.compile(r"[A-Za-z0-9가-힣_]+(?:[.-][A-Za-z0-9가-힣_]+)*")
#: 자리 → 에이전트에게 하는 말. 이 순서로 말한다
_PLACES = {"project": "about this project", "team": "of this team", "task": "about this task", "organization": "of the user's organization",
           "personal": "about the user", "agent": "that only you read"}


@dataclass(frozen=True)
class Shelf:
    """한 호출자가 찾을 수 있는 기억 — 자리마다의 수, 거기에 나오는 사람의 낱말(드문 것부터), 사람이 잠근 기억의 수."""
    places: dict[str, int] = field(default_factory=dict)
    words: tuple[str, ...] = ()
    locked: int = 0


def _strip_prompt(text: str) -> str:
    """프롬프트에서 되풀이되는 기계 틀(지난 상태 JSON · 시스템 절 · 태그 줄 · 해시태그)을 걷는다."""
    cleaned = _STATE_BLOCK.sub(" ", text or "")
    cleaned = _INJECTED_SECTION.sub(" ", cleaned)
    cleaned = _TAG_LINE.sub(" ", cleaned)
    cleaned = _HASH_TAG.sub(" ", cleaned)
    cleaned = _BRIEF_HEADER.sub(" ", cleaned)
    return cleaned


def _collect_informative(cleaned: str) -> tuple[list[tuple[int, str]], set[str], str]:
    """파일 이름 · 하이픈 결합어 · 함수/고유 식별자를 뽑고, 파일 이름과 형식 태그의 자리를 공백으로 가린 글을 돌려준다."""
    special: list[tuple[int, str]] = []
    informative: set[str] = set()
    spans: list[tuple[int, int]] = []

    for m in _FILE_RE.finditer(cleaned):
        raw = m.group(1)
        if _VERSION_RE.fullmatch(raw):
            continue
        name = raw.rsplit("/", 1)[-1].lower()
        special.append((m.start(), name))
        informative.add(name)
        spans.append(m.span(1))

    # 파일 이름 안의 하이픈(`06-memory-knowledge.md`)은 이미 파일 이름으로 뽑았으므로 건너뛴다
    def _inside_file(pos: int) -> bool:
        return any(s <= pos < e for s, e in spans)

    for m in _HYPHEN_RE.finditer(cleaned):
        if _inside_file(m.start(1)):
            continue
        tok = m.group(1).lower()
        parts = [p for p in tok.split("-") if p and not p.isdigit()]
        spans.append(m.span(1))
        if tok in kg.BOILERPLATE_TAGS or not parts or all(p in _ASKING or p in _STOPWORDS for p in parts):
            continue
        special.append((m.start(1), tok))
        informative.add(tok)

    for m in _BACKTICK_RE.finditer(cleaned):
        sym = m.group(1).strip().rsplit("/", 1)[-1].lower()
        if sym and sym not in _ASKING and sym not in kg.BOILERPLATE_TAGS:
            informative.add(sym)
    for rx in (_CAMEL_RE, _PROPER_RE, _ACRONYM_RE):
        for m in rx.finditer(cleaned):
            informative.add(m.group(0).lower())

    if not spans:
        return special, informative, cleaned
    spans.sort()
    out: list[str] = []
    cursor = 0
    for start, end in spans:
        if start < cursor:
            continue
        out.append(cleaned[cursor:start])
        out.append(" " * (end - start))
        cursor = end
    out.append(cleaned[cursor:])
    return special, informative, "".join(out)


def _all_stems(text: str) -> set[str]:
    """글 전체의 낱말 몸통과 파일 이름 · 하이픈 결합어 — 루틴 틀에서 되풀이되는 말을 빼는 데 쓴다."""
    cleaned = _strip_prompt(text)
    special, _inf, masked = _collect_informative(cleaned)
    stems = {tok for _, tok in special}
    stems.update(korean.by_stem(_words(masked)))
    return stems


def _extract_asked(text: str, *, ignore: Iterable[str] = ()) -> tuple[dict[str, tuple[set[str], set[str]]], set[str]]:
    """(사람이 쓴 낱말의 몸통 → (적은 그대로, 함께 찾을 꼴들), 파일 이름 · 함수 이름 · 고유 이름 집합).
    따옴표 · 빼기 · OR 는 여기서 찾기의 문법이 아니라 글이다."""
    skip = frozenset(ignore)
    cleaned = _strip_prompt(text)
    special, informative, masked = _collect_informative(cleaned)
    found = korean.by_stem(_words(masked))

    ordered: list[tuple[str, tuple[set[str], set[str]]]] = []
    seen: set[str] = set()
    # 일반 낱말과 파일 이름 · 하이픈 결합어를 원문 순으로 합친다
    plain_order: list[tuple[int, str, tuple[set[str], set[str]]]] = []
    low_masked = masked.lower()
    for word, forms in found.items():
        if word in _ASKING or word in skip or word in kg.BOILERPLATE_TAGS or word.isdigit():
            continue
        # 한 글자 한국어(`로` · `과` · `적`)와 말끝으로 끝난 말은 기억에 드물게 나와도 찾을 거리가 아니다
        if len(word) < 2 or (korean.written(word) and _DOING.search(word)):
            continue
        if "_" in word:
            informative.add(word)
        pos = low_masked.find(word)
        plain_order.append((pos if pos >= 0 else len(low_masked), word, forms))
    for pos, tok in special:
        if tok in _ASKING or tok in skip or tok in kg.BOILERPLATE_TAGS:
            continue
        plain_order.append((pos, tok, ({tok}, {tok})))
    plain_order.sort(key=lambda item: item[0])
    for _pos, word, forms in plain_order:
        if word not in seen:
            seen.add(word)
            ordered.append((word, forms))

    if len(ordered) > WORDS_READ:
        # 긴 프롬프트 앞부분의 지시 문장이 뒤의 파일 이름 · 함수 이름을 잘라내지 않게 정보성이 높은 낱말을 먼저 남긴다
        pri = [item for item in ordered if item[0] in informative]
        rest = [item for item in ordered if item[0] not in informative]
        kept_set = {w for w, _ in (pri[:WORDS_READ] + rest[:max(0, WORDS_READ - len(pri))])}
        ordered = [item for item in ordered if item[0] in kept_set]
    return dict(ordered), informative


def _asked(text: str) -> dict[str, tuple[set[str], set[str]]]:
    """사람이 쓴 낱말의 몸통 → (적은 그대로, 함께 찾을 꼴들). 따옴표 · 빼기 · OR 는 여기서 찾기의 문법이 아니라 글이다."""
    return _extract_asked(text)[0]


def _place(scope: str, task_id: Optional[str]) -> str:
    if scope == "task":
        key = task_id or ""
        return "project" if key.startswith(contexts.PROJECT) else "team" if key.startswith(contexts.TEAM) else "task"
    return "organization" if scope in ("workspace", "org") else scope


def _prose_body(body: Optional[str], tags: Sequence[str]) -> str:
    """기억 본문에서 태그 표기(#tag · [tag] · tags: 줄 · 첫머리의 태그 이름 표지)만 걷은 산문 본문."""
    text = body if isinstance(body, str) else ""
    if not text:
        return ""
    prose = _TAG_LINE.sub(" ", text)
    prose = _HASH_TAG.sub(" ", prose)
    prose = _LEAD_TAG.sub("", prose)
    for raw in tags or ():
        tag = str(raw or "").strip()
        if not tag:
            continue
        escaped = re.escape(tag)
        prose = re.sub(rf"(?im)^\s*{escaped}\s*[:：]\s*", "", prose)
        prose = re.sub(rf"(?im)^\s*{escaped}\s*$", "", prose)
    return prose


def _in_prose(word: str, forms: set[str], prose: str) -> bool:
    """그 낱말이 태그 표지가 아닌 기억의 실제 본문(`prose`)에 나오는가."""
    if not prose:
        return False
    if "." in word or "-" in word or "_" in word:
        return re.search(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", prose, re.IGNORECASE) is not None
    if word.isascii():
        stem = word[:max(4, len(word) - 3)]
        return re.search(rf"(?<![A-Za-z0-9_]){re.escape(stem)}", prose, re.IGNORECASE) is not None
    return locks._counter([korean.plain(forms)])(prose) > 0


def _sentence_tokens(sentence: str) -> set[str]:
    """문장 안의 비교용 낱말 묶음 — 반복되는 틀 문장을 기억 본문과 견줄 때 쓴다."""
    out: set[str] = set()
    for raw in _SENTENCE_TOKEN.findall(sentence.lower()):
        if raw.isdigit() or raw in _STOPWORDS or raw in kg.BOILERPLATE_TAGS:
            continue
        if len(raw) > 1 or korean.written(raw):
            out.add(korean.stem(raw) if korean.written(raw) else raw)
    return out


def _repeated_template_words(text: str, asked: dict[str, tuple[set[str], set[str]]], bodies: Sequence[str]) -> set[str]:
    """루틴 표지가 없을 때 글과 기억만으로 되풀이되는 틀 문장의 낱말을 가른다.
    같은 문장(내용어 `TEMPLATE_MIN_WORDS` 개 이상)의 낱말 대부분(75% 이상)이 여러 기억(`TEMPLATE_REPEATS` 건 이상)에
    되풀이되면 그 문장은 회차마다 반복되는 틀이다. 틀 문장에만 나오고 새 문장에는 없는 낱말을 돌려준다."""
    if len(bodies) < TEMPLATE_REPEATS or not asked:
        return set()
    cleaned = _strip_prompt(text)
    sentences = [s.strip() for s in _PIECE.split(cleaned) if s.strip()]
    if not sentences:
        return set()
    mem_tokens = [_sentence_tokens(b) for b in bodies if b]
    if len(mem_tokens) < TEMPLATE_REPEATS:
        return set()
    repeated_words: set[str] = set()
    fresh_words: set[str] = set()
    for sentence in sentences:
        s_toks = _sentence_tokens(sentence)
        in_sentence = _all_stems(sentence) & asked.keys()
        if not in_sentence:
            continue
        is_template = False
        if len(s_toks) >= TEMPLATE_MIN_WORDS:
            need = math.ceil(len(s_toks) * 0.75)
            hits = sum(1 for mt in mem_tokens if len(s_toks & mt) >= need)
            if hits >= TEMPLATE_REPEATS:
                is_template = True
        if is_template:
            repeated_words |= in_sentence
        else:
            fresh_words |= in_sentence
    return repeated_words - fresh_words


def _pg_query_token(tok: str) -> str:
    return f'"{tok}"' if any(ch in tok for ch in ".-") else tok


@_db_errors
def shelf(store: Any, caller: Caller, text: str, *, bound: Optional[float] = None,
          routine: bool = False, template: Optional[str] = None) -> Shelf:
    """이 호출자가 찾으면 나올 기억의 수와, `text` 의 낱말 가운데 거기에 나오는 것 — 찾기와 같은 조건(`MemoryStore._filters`)으로 센다.
    루틴에서 온 글(`routine=True`)은 회차마다 되풀이되는 틀(`template`)의 낱말을 빼고, 틀이 따로 없으면 낱말을 추천하지 않는다."""
    eng = store.engine(bound=bound)
    store.maybe_decay(bound=bound)
    now = store.now()
    if routine and not (isinstance(template, str) and template.strip()):
        asked, informative = {}, set()
    else:
        ignore = _all_stems(template) if isinstance(template, str) and template.strip() else frozenset()
        asked, informative = _extract_asked(text, ignore=ignore)
    with eng.connect() as c:
        store._deadline(c, bound)
        where = store._filters(caller, SearchQuery(mode="keyword"), now, eng.dialect.name)
        places: Counter[str] = Counter()
        for scope, task_id, count in c.execute(sa.select(E.c.scope, E.c.task_id, sa.func.count(sa.distinct(E.c.id))).select_from(_VIEW)
                                               .where(*where).group_by(E.c.scope, E.c.task_id)):
            places[_place(scope, task_id)] += count
        total = sum(places.values())
        found = _holding(c, where, asked) if places and asked else {word: set() for word in asked}
        if places and asked and any(found.values()):
            candidate_ids = sorted({
                mid for word, ids in found.items()
                if ids and (total <= FEW or len(ids) * 3 <= total)
                for mid in ids
            })[:PROSE_CHECK_MAX]
            if candidate_ids:
                hit_rows = c.execute(
                    sa.select(E.c.id, R.c.body, R.c.tags).select_from(_VIEW).where(*where, E.c.id.in_(candidate_ids))
                ).all()
                prose_by_id = {row.id: _prose_body(row.body, row.tags) for row in hit_rows}
                for word, ids in found.items():
                    if not ids:
                        continue
                    _exact, forms = asked[word]
                    # 본문 대조 범위 안에 든 기억은 태그 표지(#tag · [tag] · tags:)에만 걸린 일치를 걷는다
                    found[word] = {mid for mid in ids if mid not in prose_by_id or _in_prose(word, forms, prose_by_id[mid])}
                if not routine and not template:
                    repeated = _repeated_template_words(text, asked, [row.body or "" for row in hit_rows])
                    for word in repeated:
                        found[word] = set()
        terms = [korean.plain(forms) for _exact, forms in asked.values()]
        names, more = locks.names(c, caller, terms=terms)
    for (word, ids), forms in zip(found.items(), terms):
        ids |= {row["id"] for row in names if locks._counter([forms])(row["name"])}
    telling = [word for word, ids in found.items() if ids and (total <= FEW or len(ids) * 3 <= total)]
    ranked = sorted(telling, key=lambda word: (len(found[word]), 0 if word in informative else 1))[:WORDS_SAID]
    return Shelf(dict(places), tuple(ranked), len(names) + more)


def _holding(c: sa.Connection, where: list, asked: dict[str, tuple[set[str], set[str]]]) -> dict[str, set[str]]:
    """낱말마다 그 낱말이 든 기억의 id — 닿는 기억의 본문(`R.c.body`) 안에서만 센다(꼬리표 열은 읽지 않는다)."""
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
    hits = [R.c.search_tsv.op("@@")(sa.func.websearch_to_tsquery(_TS_CONFIG, " or ".join(_pg_query_token(t) for t in sorted({word, *exact}))))
            for word, (exact, _forms) in asked.items()]
    rows = c.execute(sa.select(E.c.id, *(hit.label(f"word_{n}") for n, hit in enumerate(hits))).select_from(_VIEW).where(*where, sa.or_(*hits))).all()
    return {word: {row[0] for row in rows if row[n + 1]} for n, word in enumerate(asked)}


def start(store: Any, caller: Caller, text: str, *, search: str, read: str, notes_tool: str, words_in: str = "the message below",
          bound: Optional[float] = None, routine: bool = False, template: Optional[str] = None) -> tuple[str, list[dict[str, Any]]]:
    """(세션을 시작할 때 할 말 — 할 말이 없으면 빈 글, 그 말이 세어 준 에이전트의 작업 메모). 메모의 글은 부르는 쪽도 싣지 않는다."""
    from backend.memory import core

    found = shelf(store, caller, text, bound=bound, routine=routine, template=template)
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


def shown_whole(body: Optional[str]) -> bool:
    """찾은 줄에 글이 통째로 실려 에이전트가 따로 열지 않고도 읽은 기억인가(D908)."""
    if not isinstance(body, str):
        return False
    _title, rest = split_title(body)
    return len(rest) <= WHOLE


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
