"""특화 에이전트의 봇 얼굴(D769, D856) - 머리의 모양, 색, 얼굴(눈)을 따로 고른다. 저장하는 이름은 `head` · `color` · `icon` 이고, 얼굴 가운데 열여섯은 역할을 말한다.

그림은 화면의 몫이다(`frontend/src/lib/agentFaces.js` - App 과 Chat 이 같은 그림을 쓴다).
"""
from __future__ import annotations

import re
import zlib
from collections import Counter
from typing import Any, Collection, Iterator, Optional, Sequence

COLORS = ("white", "gray", "blue", "teal", "green", "amber", "rose", "pink", "magenta", "violet")

# 머리의 모양은 이 열둘뿐이다(소유자 결정, D856) - 다르게 하고 싶은 것은 얼굴로 다르게 한다. 첫째가 처음부터 있던 머리이고, 머리의 이름 없이 저장한 얼굴은 이 머리로 선다
HEADS = ("classic", "cat", "antenna", "twin", "phones", "helmet", "cube", "console", "egg", "band", "port", "hexa")

# 역할: (처음 색, 처음 머리, 영어 낱말의 머리, 우리말 낱말)
ROLES = {
    "bot": ("white", "classic", "", ""),
    "code": ("gray", "console", r"cod(?:e|er|ing)(?![a-z])|software(?: engineer)?|(?:web|front.?end|back.?end|full.?stack|platform|app|ai|ml)(?: engineer)?(?![a-z])|develop[a-z]*|program[a-z]*",
             "개발자?|코딩|코드|프로그래밍|프로그래머|소프트웨어|프런트엔드|프론트엔드|백엔드"),
    "review": ("blue", "twin", r"review[a-z]*|audit[a-z]*|verif[a-z]*|inspect[a-z]*|critic[a-z]*|quality|qa(?![a-z])|test[a-z]*|check[a-z]*", "검토자?|리뷰어?|검수|검증|점검|테스트|테스터"),
    "research": ("teal", "antenna", r"research[a-z]*|search[a-z]*|investigat[a-z]*|scout[a-z]*|explor[a-z]*|literature|papers?(?![a-z])", "조사|리서치|리서처|연구원?|검색|탐색|논문|자료 수집"),
    "chart": ("green", "hexa", r"analy[a-z]*|data(?: scien[a-z]*)?(?![a-z])|statistic[a-z]*|metrics?(?![a-z])|dashboards?|insights?|forecast[a-z]*|excel(?![a-z])|spreadsheets?", "분석가?|데이터|통계|지표|엑셀|차트|시각화"),
    "pen": ("amber", "band", r"writ[a-z]*|edit[a-z]*|copy[a-z]*|blog[a-z]*|content|draft[a-z]*|document[a-z]*|summar[a-z]*|report[a-z]*|proofread[a-z]*|newsletters?",
            "글쓰기|글을|작가|작성|편집자?|에디터|원고|카피라이터|카피|블로그|문서|요약|보고서|뉴스레터|교정"),
    "palette": ("rose", "cat", r"design[a-z]*|illustrat[a-z]*|images?(?![a-z])|photo[a-z]*|video[a-z]*|art(?:ists?|work)?(?![a-z])|visual[a-z]*|ui(?![a-z])|ux(?![a-z])|logos?(?![a-z])|thumbnails?",
                "디자인|디자이너|이미지|그림|영상|사진|일러스트|로고|썸네일"),
    "compass": ("pink", "helmet", r"cad(?![a-z])|freecad|mechanic[a-z]*|engineer[a-z]*|hardware|3d(?![a-z])|electronic[a-z]*|circuits?|manufactur[a-z]*|architect[a-z]*",
                "캐드|기계|설계자?|공학|엔지니어|도면|제조|회로|하드웨어|건축"),
    "book": ("magenta", "egg", r"teach[a-z]*|tutor[a-z]*|study[a-z]*|learn[a-z]*|educat[a-z]*|coach[a-z]*|courses?(?![a-z])|lessons?|quiz[a-z]*|exams?(?![a-z])", "교육|학습|과외|강의|선생님?|튜터|공부|코치|수업|시험"),
    "chat": ("violet", "phones", r"support(?!s|ed|ing)|customers?(?: service| support)?|help.?desk|reception[a-z]*|concierge|communit[a-z]*|faq|chatbot|onboard[a-z]*|moderat[a-z]*", "고객 지원|고객|상담사?|응대|문의|민원|커뮤니티"),
    "megaphone": ("rose", "phones", r"market(?:er|ers|ing)(?![a-z])|promot[a-z]*|advert[a-z]*|campaigns?|brand[a-z]*|social|instagram|sns(?![a-z])|seo(?![a-z])|growth|influencer|tiktok|youtube",
                  "마케팅|마케터|홍보|광고|브랜드|브랜딩|인스타그램|인스타|캠페인|유튜브|소셜"),
    "calendar": ("white", "cube", r"plan(?:s|ner|ners|ning)?(?![a-z])|schedul[a-z]*|calendars?|coordinat[a-z]*|organi[sz][a-z]*|roadmaps?|(?:project|product) manage[a-z]*|meetings?|events?(?![a-z])|travel|trips?(?![a-z])|secretary",
                 "일정|계획|기획자?|스케줄|비서|로드맵|여행|회의|행사|매니저"),
    "briefcase": ("gray", "classic", r"financ[a-z]*|account(?:ant|ants|ing)(?![a-z])|budget[a-z]*|invoic[a-z]*|tax(?:es)?(?![a-z])|invest(?:or|ors|ment|ments|ing)?(?![a-z])|stocks?(?![a-z])|legal|lawyers?|contracts?|sales|business|recruit[a-z]*|payroll|bookkeep[a-z]*",
                  "재무|회계사?|세무사?|투자|예산|정산|주식|계약|법률|변호사|영업|사업|채용|경영|경리|가계부"),
    "server": ("blue", "cube", r"(?:devops|infra[a-z]*|cloud|security|releases?|reliability)(?: engineer)?(?![a-z])|deploy[a-z]*|servers?|incidents?|ops(?![a-z])|operat(?:ions|or|ors)(?![a-z])|sre(?![a-z])|monitor[a-z]*|kubernetes|docker|sysadmin",
               "운영|배포|서버|인프라|모니터링|보안|장애|클라우드"),
    "flask": ("teal", "port", r"scien[a-z]*|physic[a-z]*|chemi[a-z]*|biolog[a-z]*|math[a-z]*|experiment[a-z]*|simulat[a-z]*|labs?(?![a-z])|theor[a-z]*", "과학자?|물리|화학|생물|수학|실험|시뮬레이션"),
    "globe": ("amber", "antenna", r"translat[a-z]*|locali[sz][a-z]*|interpret[a-z]*|multilingual|i18n", "번역가?|통역사?|현지화|다국어"),
}

# 역할이 정해 주지 않는 얼굴 - 사람이 고르는 창에서만 고른다. 옛 아이콘의 이름(`OLD_ICONS`)은 쓰지 않는다 - 읽을 때 다른 얼굴로 옮겨진다
MORE_FACES = (
    "squeeze", "bigdot", "brackets", "hearts", "equalizer", "nabla", "dots", "panes", "smile", "bolt", "monocle", "hash", "lids", "pulse", "forward", "partial", "braces",
    "ellipsis", "bigstar", "updown", "bigeyes", "sum", "scanner", "rank", "moons", "sight", "wink", "pi", "domes", "focus", "signal", "plus", "slider", "halves", "root",
    "angles", "checker", "uneven", "iris", "funnel", "gems", "dial", "lean", "integral", "quotes", "stairs", "power", "arches",
)
FACES = frozenset((*ROLES, *MORE_FACES))

# 전에 저장한 얼굴의 아이콘 이름 - 파일을 다시 쓰지 않고 읽을 때 옮긴다
OLD_ICONS = {
    "terminal": "code", "git-branch": "code", "eye": "review", "search": "research", "gauge": "chart", "activity": "chart", "pencil": "pen", "file": "pen",
    "layers": "palette", "hammer": "compass", "wrench": "compass", "inbox": "chat", "users": "chat", "bell": "megaphone", "tasks": "calendar", "clock": "calendar",
    "sigma": "flask", "coffee": "bot", "star": "bot",
}

_WORDS = {role: re.compile(rf"(?<![a-z])(?:{en})|{ko}", re.IGNORECASE) for role, (_, _, en, ko) in ROLES.items() if en}

Face = dict[str, str]
# 엔진의 줄과 스레드에 얼굴을 싣는 칸 - 사진인 얼굴에는 없다
PROFILE = ("profile_icon", "profile_color", "profile_head")


def _found(text: Any) -> Iterator[tuple[int, int, str]]:
    if isinstance(text, str):
        for role, words in _WORDS.items():
            for match in words.finditer(text):
                yield match.start(), match.end(), role


def role_of(name: Any, agent_id: Any = "", description: Any = "") -> str:
    """하는 일의 낱말로 고른 역할. 이름은 끝의 낱말이 하는 일이고(Code reviewer 는 검토), 설명은 앞의 낱말이 하는 일이다."""
    for text in (name, str(agent_id or "").replace("_", " ")):
        if found := max(_found(text), key=lambda hit: (hit[1], -hit[0]), default=None):
            return found[2]
    found = min(_found(description), key=lambda hit: (hit[0], -hit[1]), default=None)
    return found[2] if found else "bot"


def _first(icon: str) -> tuple[str, str]:
    """그 얼굴의 처음 색과 처음 머리. 역할이 아닌 얼굴은 기본 얼굴의 것이다."""
    return ROLES.get(icon, ROLES["bot"])[:2]


def _from(names: Sequence[str], first: str) -> list[str]:
    """`first` 부터 한 바퀴."""
    at = names.index(first)
    return [*names[at:], *names[:at]]


def shown(icon: Any, color: Any, head: Any = None) -> Face:
    """저장된 이름들을 지금 그리는 얼굴로 읽는다. 모르는 이름은 기본 얼굴 · 그 역할의 색 · 처음 머리다."""
    face = OLD_ICONS.get(icon, icon) if isinstance(icon, str) else "bot"
    face = face if face in FACES else "bot"
    return {"icon": face, "color": color if color in COLORS else _first(face)[0], "head": head if head in HEADS else HEADS[0]}


def choose(name: Any, agent_id: Any, description: Any, *, icon: Optional[str] = None, color: Optional[str] = None, head: Optional[str] = None, taken: Collection[Face] = ()) -> Face:
    """새 에이전트의 얼굴. 비운 칸만 고른다. 같은 얼굴이 이미 그 색이면 다음 색이고, 머리는 다른 에이전트(`taken`)가 가장 적게 쓴 것이라 나란히 서도 갈린다."""
    face = icon or role_of(name, agent_id, description)
    first_color, first_head = _first(face)
    if color is None:
        same = {one["color"] for one in taken if one["icon"] == face}
        color = next((one for one in _from(COLORS, first_color) if one not in same), first_color)
    if head is None:
        worn = Counter(one["head"] for one in taken)
        head = min(_from(HEADS, first_head), key=lambda one: worn[one])
    return {"icon": face, "color": color, "head": head}


def unsaved(doc: dict[str, Any]) -> Face:
    """고른 얼굴이 없는 문서의 얼굴. 만들 때 받은 얼굴이 문서에 있으면 그것이고, 없으면 역할의 눈과 id 로 정한 색 · 머리다. 머리를 고를 수 있기 전에 만든 에이전트도 id 로 서로 다른 머리를 받는다."""
    icon, color, head = doc.get("profileIcon"), doc.get("profileColor"), doc.get("profileHead")
    by_id = zlib.crc32(str(doc.get("id")).encode("utf-8"))
    if not isinstance(icon, str) or icon not in FACES:
        icon = role_of(doc.get("name"), doc.get("id"), doc.get("description"))
    if color not in COLORS:
        color = COLORS[by_id % len(COLORS)]
    if head not in HEADS:
        head = HEADS[by_id // len(COLORS) % len(HEADS)]
    return {"icon": icon, "color": color, "head": head}
