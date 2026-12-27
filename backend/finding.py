"""낱말로 줄을 찾는다 - 채팅의 스킬 · 툴 · 앱 찾기(`nabla_skills_search` · `nabla_tools_search` · `nabla_apps_list`)가 함께 쓴다.

모델도 네트워크도 부르지 않는다. 한글은 조사를 떼고 두 글자씩 견줘 `문의를 분류` 로 `문의 분류하기` 를 찾는다. 하려는 일(`이슈 정리`)이나 한국어 이름(`노션`)으로 앱을 찾는 것은
특화 에이전트에 붙일 것을 고르는 엔진(`agent_kit`)의 낱말표가 하고, 그 엔진이 없는 판(D807)에서는 이름과 설명의 말로만 찾는다.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from backend import optional_modules

_WORD = re.compile(r"[a-z0-9]+|[가-힣]+")
_ENDING = re.compile(r"(?:으로|에서|에게|한테|까지|부터|처럼|마다|이나|거나|하거나|하고|하며|하여|해서|하는|하기|할|합니다|한다|된다|해|을|를|은|는|이|가|의|에|로|와|과|도|만)$")
_MAKE = re.compile(r"만[들든듭]")                # 영어의 make 처럼 어느 줄에나 있어 가려 주는 것이 없다
_COMMON = frozenset(("the and for with from that this into its their your our are was were will can use uses using used when then each every all any new "
                     "make makes made work works job agent agents skill skills tool tools step steps person user 에이전 이전 전트 스킬 도구 사용 작업 합니 니다 한다").split())


def terms(text: str) -> frozenset[str]:
    """글을 견줄 조각 - 영어는 어미를 뗀 낱말, 한글은 조사를 떼고 두 글자씩이다(`문의를 분류` 와 `문의 분류하기` 가 겹치게)."""
    out: set[str] = set()
    for word in _WORD.findall(text.casefold()):
        if word[0] < "가":
            if len(word) > 2 and word not in _COMMON:
                out.add(re.sub(r"(?:ing|ed|es|s)$", "", word) if len(word) > 4 else word)
            continue
        if _MAKE.match(word):
            continue
        stem = _ENDING.sub("", word) or word
        out.update(pair for pair in (stem[i:i + 2] for i in range(len(stem) - 1)) if pair not in _COMMON)
    return frozenset(out)


def search(rows: Iterable[dict[str, Any]], query: str, keys: tuple[str, ...], *, name: str = "id") -> list[dict[str, Any]]:
    """찾는 말에 맞는 줄만, 잘 맞는 차례로. 이름 그대로가 맨 앞이고 낱말이 모두 있는 줄, 일부만 있는 줄이 뒤따른다. 빈 말이면 받은 차례 전부다."""
    needle = query.strip().casefold()
    listed = list(rows)
    if not needle:
        return listed
    asked, parts = terms(needle), needle.split()
    scored = []
    for index, row in enumerate(listed):
        text = " ".join(str(value) for key in keys for value in (row.get(key) if isinstance(row.get(key), (list, tuple)) else [row.get(key) or ""]))
        hay = text.casefold()
        if str(row.get(name) or "").casefold() == needle:
            score = 3.0
        elif all(part in hay for part in parts):
            score = 2.0
        else:
            score = len(asked & terms(text)) / len(asked) if asked else 0.0
            score = score if score >= 0.5 else 0.0
        if score:
            scored.append((-score, index, row))
    return [row for _, _, row in sorted(scored, key=lambda item: item[:2])]


def apps(rows: Iterable[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """앱 찾기 - 이름 · 설명 · 분류의 말로 찾는다. 붙일 것을 고르는 엔진이 있으면 한국어 이름과 하려는 일로도 찾는다."""
    if optional_modules.present("backend.agent_kit"):
        return optional_modules.lazy("backend.agent_kit").app_search(rows, query)
    return search(rows, query, ("id", "name", "description", "category"))
