"""한국어 낱말을 찾는 규칙 — 조사 · 말끝 · 띄어쓰기가 달라도 같은 낱말을 찾는다.

색인(FTS5 `unicode61`)은 빈칸과 문장 부호로만 낱말을 가른다. 그래서 `배포는` · `배포한다` · `배포할까` 가 서로 다른 낱말이고, `결제모듈` 은 `결제 모듈` 을, `API` 는 `API를` 을 찾지 못한다.
사전이나 형태소 분석기 없이, 찾을 낱말의 몸통에 실제로 붙는 꼴만 함께 묻는다. 앞부분이 같다고 다 찾지는 않는다 — `목요일` 은 `목요일반` 을, `로그` 는 `로그인` 을 찾지 않는다.

꼴 하나는 그대로 견줄 낱말이다. 끝의 `*` 는 뒤가 더 이어져도 된다는 표시(`배포하*` 는 `배포하면` · `배포하는데` 를 찾는다)고, 가운데의 빈칸은 이어 선 두 낱말이다. `match` 가 FTS5 식으로 옮긴다.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

#: 꼴을 넓히는 낱말의 수 — 긴 글로 찾을 때(새 대화의 첫 말) 질의가 끝없이 커지지 않게 앞의 것부터다
EXPANDED = 16

_HANGUL = re.compile("[가-힣]")
_RUN = re.compile("[가-힣]+|[^가-힣]+")
_WORD = re.compile("[0-9가-힣]++(?<=[가-힣])")                     # 숫자가 앞에 선 낱말(`10시`)도 한글 낱말이다
_LATIN = re.compile(r"(?=[a-z0-9_]*[a-z])[a-z0-9_]{2,}")
_MAX = 32                                                    # 이보다 긴 낱말은 꼴을 넓히지 않는다

# 몸통 뒤에 붙는 것 — 받침이 있는 몸통, 없는 몸통, 어느 쪽이든
_FINAL = ("은", "을", "과")
_OPEN = ("는", "가", "를", "와", "다", "였*")
_EITHER = ("의", "도", "만", "이*", "에*", "들*", "까지*", "부터*", "마다*", "입니다")
#: `하다` · `되다` 가 붙은 말(배포한다 · 초기화된다)의 첫 글자. 몸통이 두 글자 이상일 때만 본다(`위한` · `통해` 는 가르지 않는다)
_VERB = "하한할함합해했되된될됨됩돼됐"
_VERB_FORMS = tuple(first + "*" for first in _VERB)
_VERB_TAIL = re.compile(rf"(.{{2,}}?)[{_VERB}]")
#: 찾는 말에서 떼는 조사. 몸통 뒤의 나머지가 통째로 맞아야 한다
_TAIL = re.compile("(?:들)?(?:에서|에게|에|으로|로|까지|부터|마다|처럼|보다|밖에)?"
                   "(?:은|는|이|가|을|를|의|도|만|과|와|이나|나|이랑|랑|이야|야|이에요|예요|인가요|인가|인지|인데|입니까|입니다|이고|이며|이다)?")
#: 조사로도, 낱말의 끝으로도 쓰는 글자(전문가 · 주간회의 · 해상도 · 바나나) — 떼지 않은 낱말로도 찾는다
_AMBIGUOUS = frozenset("가의도만과와나랑야")

# 한 글자 몸통(앱 · 셸 · 팀)은 다른 낱말이 되기 쉬워(`앱의` 는 괜찮아도 `회의` · `속도` 는 아니다) 헷갈리지 않는 조사만 붙인다
_ONE_FINAL, _ONE_OPEN, _ONE_EITHER = ("은", "이", "을"), ("는", "가", "를"), ("에", "에는", "에서")
#: 한 글자이지만 찾는 말이 아닌 것 — 대명사 · 의존 명사 · 단위 · 부사와, 움직씨 · 그림씨의 몸통
_NOT_NOUNS = frozenset("이그저제내네넌난나너왜뭐뭘걸게건거것수때좀더덜잘안못다또꼭참한할해된될돼되하줘봐자고및등중전후뒤앞위속밖곳번개명분초시일월년주총각매새첫단약본양측간외예응음아어오와야요죠"
                       "있없같많작높낮좋싫크보쓰가온읽듣먹찾받넣")
#: 어느 글에나 있는 말 — 찾는 말이 이것뿐일 때만 센다. 세면 `커밋할 때 규칙` 에 `배포할 때` 가 든 기억이 앞선다
_FILLER = frozenset("""
그리고 하지만 그러나 그래서 그런데 그러면 그러니까 또는 혹은 또한 그냥 다시 지금 이제 대한 대해 대해서 위한 위해 위해서 통한 통해 통해서 따라 따라서 따른 관한 관해 때문 이런 그런 저런 어떤 무슨
이거 그거 저거 이것 그것 저것 여기 거기 저기 이렇게 그렇게 저렇게 어떻게 언제 어디 어느 누가 누구 무엇 얼마나 하는 하고 하면 해서 해야 하지 하나 하는데 한다 했다 되는 되면 되고 되나 된다 됐다 있는 있다 있고
있어 있나 있을 없는 없다 없고 없어 없이 같은 같이 해줘 해라 주세요 줘요 싶어 싶은 좋겠어 알려줘
""".split())


def written(text: str) -> bool:
    """한글이 든 글인가."""
    return _HANGUL.search(text) is not None


def _final(stem: str) -> int:
    return (ord(stem[-1]) - ord("가")) % 28


def _joins(stem: str, tail: str) -> bool:
    """이 몸통 뒤에 올 수 있는 조사인가 — 받침이 정한다(`서울로` · `부산으로`)."""
    final = _final(stem)
    if tail.startswith("으로"):
        return final not in (0, 8)
    if tail[0] == "로":
        return final in (0, 8)
    if tail[0] in "은이을과":
        return final != 0
    return final == 0 or tail[0] not in "는가를와나랑야예"


def _bare(word: str) -> str:
    """조사를 뗀 낱말. 몸통은 두 글자 이상이다 — 두 글자 낱말에서는 헷갈리지 않는 `은 · 는 · 을 · 를` 만 뗀다(`앱을` → `앱`)."""
    if len(word) == 2 and word[1] in "은는을를" and _WORD.fullmatch(word[0]) and word[0] not in _NOT_NOUNS and _joins(word[0], word[1]):
        return word[0]
    for cut in range(2, len(word)):
        if _WORD.fullmatch(word[:cut]) and _TAIL.fullmatch(word[cut:]) and _joins(word[:cut], word[cut:]):
            return word[:cut]
    return word


def stem(word: str) -> str:
    """찾는 낱말의 몸통 — `배포하려면` · `배포를` → `배포`. 한글 낱말이 아니면 그대로다."""
    if len(word) > _MAX or not _WORD.fullmatch(word):
        return word
    verb = _VERB_TAIL.match(word)
    return _bare(verb[1] if verb and _WORD.fullmatch(verb[1]) else word)


def _parts(word: str) -> list[str]:
    """글자가 섞인 낱말을 나눈다 — `테스트db가` → `테스트` · `db`, `api를` → `api`. 영어 뒤의 조사 · 말끝은 버린다."""
    runs = _RUN.findall(word)
    if len(runs) == 1 or _WORD.fullmatch(word) or len(word) > _MAX:
        return [word]
    kept = [run for n, run in enumerate(runs) if not (n and _WORD.fullmatch(run) and (run[0] in _VERB or _TAIL.fullmatch(run)))]
    return kept if all(_LATIN.fullmatch(run) or _WORD.fullmatch(run) for run in kept) else [word]


def _forms(body: str) -> set[str]:
    """몸통 하나가 글 속에서 서는 꼴들."""
    if _LATIN.fullmatch(body):                               # 영어 낱말의 끝소리는 글자로 알 수 없다
        tails: tuple[str, ...] = (*_FINAL, *_OPEN, *_EITHER, "로*", "으로*", *_VERB_FORMS)
    elif not _WORD.fullmatch(body):
        return {body}
    elif len(body) == 1:
        if body in _NOT_NOUNS:
            return {body}
        tails = (*(_ONE_FINAL if _final(body) else _ONE_OPEN), *_ONE_EITHER, "으로" if _final(body) not in (0, 8) else "로")
    else:
        tails = (*(_FINAL if _final(body) else _OPEN), "으로*" if _final(body) not in (0, 8) else "로*", *_EITHER, *_VERB_FORMS)
    return {body, *(body + tail for tail in tails)}


def _filler(body: str) -> bool:
    return body in _FILLER or body in _NOT_NOUNS


def _apart(word: str) -> set[str]:
    """붙여 쓴 낱말을 띄어 쓴 꼴 — `결제모듈` → `결제 모듈*`. 두 낱말이 이어 서야 맞으므로 어디서 갈라지는지 몰라도 된다."""
    if not 3 <= len(word) <= 10 or not _WORD.fullmatch(word):
        return set()
    return {f"{word[:cut]} {word[cut:]}*" for cut in range(1, len(word) - 1) if cut > 1 or word[0] not in _NOT_NOUNS}


def terms(words: Iterable[str]) -> list[tuple[set[str], set[str]]]:
    """찾는 낱말마다 (적은 그대로, 함께 찾을 꼴들) — `by_stem` 의 값이다."""
    return list(by_stem(words).values())


def by_stem(words: Iterable[str]) -> dict[str, tuple[set[str], set[str]]]:
    """낱말의 몸통 → (적은 그대로, 함께 찾을 꼴들). 몸통이 같은 낱말은 하나로 세고, 어느 글에나 있는 말은 다른 낱말이 있으면 세지 않는다."""
    order: list[str] = []
    typed: dict[str, set[str]] = {}
    for word in words:
        for part in _parts(word):
            body = stem(part)
            order.append(body)
            typed.setdefault(body, set()).add(word)

    if not all(map(_filler, typed)):
        typed = {body: exact for body, exact in typed.items() if not _filler(body)}
    found: dict[str, set[str]] = {}
    for body, exact in typed.items():
        forms = set(exact)
        if len(found) < EXPANDED and len(body) <= _MAX:
            forms |= _forms(body) | _apart(body)
            for word in exact:
                if word == body or not _WORD.fullmatch(word):
                    continue
                forms |= _apart(_bare(word))                 # `접근권한` 처럼 `한` 이 말끝이 아닌 낱말
                if len(word) > 2 and word[-1] in _AMBIGUOUS:
                    forms |= _forms(word) | _apart(word)
        found[body] = forms
    for before, after in zip(order, order[1:]):              # `커밋 메시지` 로 `커밋메시지는` 을 찾는다
        joined = before + after
        if before != after and before in found and after in found and 2 < len(joined) <= _MAX and written(joined):
            for body in (before, after):
                if len(found[body]) > 1:                     # 꼴을 넓힌 낱말만
                    found[body].add(joined + "*")
    return {body: (typed[body], forms) for body, forms in found.items()}


def match(forms: Iterable[str]) -> str:
    """꼴들 가운데 하나라도 맞는 FTS5 식."""
    return " OR ".join(f'"{form[:-1]}" *' if form.endswith("*") else f'"{form}"' for form in sorted(forms))


def plain(forms: Iterable[str]) -> set[str]:
    """색인 없이 낱말의 앞을 견줄 때의 글자들."""
    return {form.rstrip("*") for form in forms}


def latin(word: str) -> Optional[str]:
    """조사가 붙은 영어 낱말의 영어 — `nabla의` → `nabla`. 아니면 None."""
    parts = _parts(word)
    return parts[0] if len(parts) == 1 and parts[0] != word and _LATIN.fullmatch(parts[0]) else None


def is_word(word: str) -> bool:
    """한글 낱말인가 — 숫자가 앞에 서도 된다(`10시`)."""
    return _WORD.fullmatch(word) is not None
