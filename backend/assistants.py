"""사람이 연결해 쓰는 개인 비서의 목록 한 벌(D772) - 서비스 id, 이름, 연결의 `service` 칸, 사람이 부르는 별명.

비서를 하나 더할 때 고치는 목록은 둘이다: 이 파일과 화면의 `frontend/src/lib/botServices.js`. 두 벌이 같고 화면의 표들이 그것을 다 싣는지는
`tests/surface/test_assistant_list.py` 가 잰다. CLI 와 신뢰 정책이 무거운 모듈 없이 읽도록 아무것도 import 하지 않는다."""
from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple, Optional
from urllib.parse import urlsplit


class Assistant(NamedTuple):
    id: str                                 # 서비스 id 이자 그 비서의 연결 id · 기억 구역
    name: str                               # 만든 곳이 부르는 이름. OpenAI 는 글 속에서 `dots`, 이름만 적는 자리에서 `Dots` 로 쓰고 한 사람의 것 하나가 dot 이다 - id 는 dot 그대로다
    service: str                            # 연결 문서의 `service` 칸(dot 은 ChatGPT 의 커넥터로 붙는다)
    aliases: tuple[str, ...]                # 메시지의 받는 이로 알아듣는 이름
    title: str                              # 어디의 비서인지까지 적은 이름 - 붙은 비서가 이 이름으로 선다(D775)
    strengths: str                          # 연결한 비서에게 맡길 만한 일(D925)
    many: bool = False                      # 한 앱에서 봇을 여럿 만든다 - 봇마다 제 이름으로 선다


#: Agent Hub 에 늘 서는 클라우드 비서 - 차례가 화면의 차례다(D634)
ASSISTANTS: tuple[Assistant, ...] = (
    Assistant("grok-bot", "Grok Bot", "grok-bot", ("grok", "grok bot"), "Grok Bot", "News and trends on X", many=True),
    Assistant("dot", "Dots", "chatgpt", ("dot", "dots", "chatgpt dot", "chatgpt dots"), "ChatGPT dot", "Scheduled checks and phone alerts"),
    Assistant("muse", "Muse", "muse", ("muse", "meta muse"), "Meta Muse", "Reminders and phone updates"),
    Assistant("claude-duet", "Duet", "claude-duet", ("duet", "claude duet"), "Claude Duet", "Follow-ups while this computer is off"),
    Assistant("gemini", "Gemini", "gemini", ("gemini", "google gemini"), "Gemini", "Email and calendar"),
)
IDS: tuple[str, ...] = tuple(a.id for a in ASSISTANTS)

#: 개인 에이전트 문서의 `service` 칸이 받는 값
SERVICES: tuple[str, ...] = ("claude-duet", "cursor", "claude", "chatgpt", "dot", "grok-bot", "muse", "gemini", "spark", "claude-scheduled", "hermes", "other")

# 제품별 별명(D935). 커넥터가 같아도 받는 이름은 나누고, 고정 연결과 신뢰 구역(IDS)은 늘리지 않는다.
ALIASES: dict[str, tuple[str, ...]] = {
    **{a.id: a.aliases for a in ASSISTANTS}, "hermes": ("hermes",),
    "chatgpt": ("chatgpt",), "claude": ("claude",), "cursor": ("cursor",),
}
PRODUCTS = {alias: product for product, aliases in ALIASES.items() if product != "hermes" for alias in aliases}

#: 붙은 비서의 이름(D775) - 서비스 → 어디의 비서인지까지 적은 이름. 여기 없는 앱은 앱이 댄 이름 그대로 선다
TITLES: dict[str, str] = {**{a.id: a.title for a in ASSISTANTS}, "chatgpt": "ChatGPT", "claude": "Claude"}
#: 봇을 여럿 두지 않는 비서 - 이름 하나에 번호로 갈린다(`Claude Duet 1` · `Claude Duet 2`)
SINGLE: frozenset[str] = frozenset(TITLES) - {a.id for a in ASSISTANTS if a.many}
#: 봇마다 제 사진을 두는 앱(D873) - 사진이 아직 없는 봇에게 달라고 한다
WITH_PICTURES: frozenset[str] = frozenset({"grok-bot"})
# 앱이 스스로를 부르는 말 - 이것만 댄 것은 이름을 대지 않은 것이다
_PLAIN: dict[str, frozenset[str]] = {
    service: frozenset({service, title.lower()}).union(*(a.aliases for a in ASSISTANTS if service in (a.id, a.service)))
    for service, title in TITLES.items()
}
_PLAIN["claude-duet"] |= {"claude", "claude.ai"}
_PLAIN["grok-bot"] |= {"cursor"}


def app_behind(redirects: Iterable[object]) -> Optional[str]:
    """앱이 등록하며 적은 돌아갈 주소들 → 이름보다 주소로 알아볼 앱의 서비스 id, 이름으로 충분하면 None.

    Grok Bot 은 `Cursor` 라는 이름으로 등록하고 cursor.com 으로 돌아간다(D873). Cursor 편집기도 그 주소를 함께 적지만 제 앱 주소(`cursor://`)가 있고 봇의 주소가 없다."""
    schemes, hosted = set(), []
    for one in redirects:
        try:
            uri = urlsplit(one) if isinstance(one, str) else None
        except ValueError:
            continue
        if uri is not None:
            schemes.add(uri.scheme)
            hosted += [uri.path] if uri.scheme == "https" and uri.hostname in ("cursor.com", "www.cursor.com") else []
    if "grokbot" in schemes or any(path.startswith("/bot/") for path in hosted) or (hosted and "cursor" not in schemes):
        return "grok-bot"
    return None


def own_name(service: str, said: str) -> bool:
    """그 비서만의 이름을 댔는가. `Claude` · `duet` · `Claude Duet 2` 처럼 앱의 이름이나 거기에 번호만 붙인 말은 아니다."""
    words = said.lower().split()
    return " ".join(words[:-1] if len(words) > 1 and words[-1].isdecimal() else words) not in _PLAIN.get(service, ())


def shown_name(service: str, said: str, number: int) -> str:
    """화면에 서는 이름(D775) - 제 이름을 댔으면 그 이름이고, 앱의 이름뿐이면 어디의 비서인지와 번호다. 봇을 여럿 두는 앱은 연결이 하나면 번호가 없다."""
    title = TITLES.get(service)
    if title is None or own_name(service, said):
        return said
    return f"{title} {number}" if service in SINGLE or number > 1 else title
