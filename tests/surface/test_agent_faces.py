"""특화 에이전트의 봇 얼굴(D769 · D856) - `backend/agent_faces.py` 의 역할 · 색 · 머리 규칙과, 같은 표를 든 화면 쪽 `frontend/src/lib/agentFaces.js`.

머리 열둘과 색 열과 얼굴(눈) 예순넷을 따로 고르고, 얼굴 열여섯은 역할을 말한다. 만들기 전의 얼굴은 화면이, 만든 뒤의 얼굴은 서버가 고르므로 두 쪽의 표와 규칙이 한 글자라도
다르면 만든 순간 얼굴이 바뀐다 - 그래서 표를 통째로, 규칙은 같은 이름 수천 개로 맞대 본다. node 가 없으면 화면 쪽 시험만 skip 이다(CI 의 프런트 단계는 `NABLA_REQUIRE_FRONTEND_TOOLS=1` 로 실패로 바꾼다).
"""
from __future__ import annotations

import itertools
import json
import os
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT
from backend import agent_faces as faces

FACES_JS = REPO_ROOT / "frontend" / "src" / "lib" / "agentFaces.js"
PICTURES = REPO_ROOT / "frontend" / "src" / "assets" / "agent-heads"

RUNNER = r"""
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
const [modPath, callsPath] = process.argv.slice(2)
const mod = await import(pathToFileURL(modPath).href)
const { HEAD_SEATS } = await import(new URL('./agentHeads.js', pathToFileURL(modPath)))
const { agents, creations, saved } = JSON.parse(readFileSync(callsPath, 'utf8'))
const colors = [...mod.FACE_COLORS.keys()], heads = [...mod.FACE_HEADS.keys()]
const out = {
  colors: [...mod.FACE_COLORS],
  heads: [...mod.FACE_HEADS],
  seats: HEAD_SEATS,
  roles: [...mod.FACE_ROLES].map(([id, role]) => ({ id, ...role })),
  faces: [...mod.FACES].map(([id, face]) => ({ id, name: face.name, eyes: face.eyes })),
  picked: agents.map((agent) => mod.roleOf(agent)),
  shown: saved.map((face) => mod.shownFace(face)),
  created: [],
  fit: [14, 16, 20, 22, 24, 28, 30, 32, 40, 48, 72, 88].map((size) => mod.eyeFit(size)),
}
// 화면이 차례로 만든다 - 앞서 만든 얼굴을 다음 얼굴이 피한다
const others = []
for (const agent of creations) { const face = mod.newFace(agent, others); others.push(face); out.created.push(face) }
out.free = [[], [{ color: 'white', head: 'classic' }], [...colors.map((color) => ({ color })), ...heads.map((head) => ({ head }))],
  [...colors.filter((color) => color !== 'rose').map((color) => ({ color })), ...heads.filter((head) => head !== 'egg').map((head) => ({ head }))],
  [null, { image: 'data:' }]].map((others) => mod.freeBody(others))
out.seat = [mod.eyeSeat({ icon: 'bot', head: 'port' }, 1.32), mod.eyeSeat({ icon: 'book', head: 'port' }, 1.32), mod.eyeSeat({ icon: 'book', head: 'port' }, 1.08)]
process.stdout.write(JSON.stringify(out))
"""

# (이름, id, 설명, 역할, 왜)
ROLE_CASES = [
    # 이름은 끝의 낱말이 하는 일이다 - 앞의 낱말은 무엇을 다루는지다
    ("Code reviewer", "", "", "review", "끝의 낱말"),
    ("Reviewer of code", "", "", "code", "끝의 낱말"),
    ("Research writer", "", "", "pen", "끝의 낱말"),
    ("Design system documentation", "", "", "pen", "끝의 낱말"),
    # 같은 자리에서 끝나면 긴 구절이 이긴다
    ("Frontend engineer", "", "", "code", "front-end engineer 는 기계 공학이 아니다"),
    ("Release engineer", "", "", "server", "긴 구절"),
    ("Engineer", "", "", "compass", "혼자 선 engineer"),
    ("Data scientist", "", "", "chart", "data scientist 는 분석가다"),
    ("Scientist", "", "", "flask", "혼자 선 scientist"),
    ("Customer support", "", "", "chat", "긴 구절"),
    ("Product manager", "", "", "calendar", "긴 구절"),
    # 대소문자 · 띄어쓰기 · 붙임표
    ("FRONT-END ENGINEER", "", "", "code", "대문자"),
    ("fullstack", "", "", "code", "붙여 쓴 말"),
    ("QA", "", "", "review", "두 글자 낱말"),
    ("i18n", "", "", "globe", "숫자가 든 낱말"),
    # 낱말의 머리에서만 맞는다 - 다른 낱말의 가운데 · 꼬리는 그 역할이 아니다
    ("Latest news", "", "", "bot", "latest 의 test"),
    ("Smart helper", "", "", "bot", "smart 의 art"),
    ("Taxonomy", "", "", "bot", "tax 로 시작하는 다른 낱말"),
    ("Marketplace", "", "", "bot", "market 으로 시작하는 다른 낱말"),
    ("Planet guide", "", "", "bot", "plan 으로 시작하는 다른 낱말"),
    ("Cadence", "", "", "bot", "cad 로 시작하는 다른 낱말"),
    # 우리말
    ("코드 리뷰어", "", "", "review", "우리말도 끝의 낱말"),
    ("번역가", "", "", "globe", "우리말 한 낱말"),
    ("논문 요약", "", "", "pen", "우리말도 끝의 낱말"),
    ("고객 지원", "", "", "chat", "띄어 쓴 구절"),
    ("여행 플래너 비서", "", "", "calendar", "우리말"),
    ("인스타그램 마케터", "", "", "megaphone", "우리말"),
    ("회로 설계자", "", "", "compass", "우리말"),
    ("수학 과외", "", "", "book", "수학을 가르치는 일이지 과학이 아니다"),
    ("엑셀 정리", "", "", "chart", "우리말"),
    # 이름이 말하지 않으면 id, 그다음이 설명이다
    ("Ada", "code_reviewer", "", "review", "id 의 밑줄은 띄어쓰기다"),
    ("Ada", "release_bot", "Writes the notes", "server", "id 가 설명보다 먼저다"),
    ("Release notes", "blog_writer", "Translates", "server", "이름이 id 보다 먼저다"),
    ("Ada", "ada", "Reviews pull requests and writes a summary", "review", "설명은 앞의 낱말이 하는 일이다"),
    ("Ada", "ada", "Writes reports about sales data", "pen", "설명은 앞의 낱말이 하는 일이다"),
    ("Ada", "ada", "조사한 내용을 요약한다", "research", "우리말 설명도 앞의 낱말"),
    ("Ada", "ada", "Frontend engineer for the billing team", "code", "설명도 같은 자리면 긴 구절"),
    ("Ada", "ada", "Supports the whole team", "bot", "supports 는 고객 지원이 아니다"),
    # 아무 일도 말하지 않는다
    ("Ada", "ada", "", "bot", "모르는 이름"),
    ("", "", "", "bot", "빈 문서"),
    ("도우미", "helper", "무엇이든 돕는다", "bot", "모르는 우리말"),
]

# 화면과 서버의 규칙을 맞대 볼 낱말 - 역할마다의 낱말과, 어느 역할도 아닌 낱말
WORDS = ("Code", "software engineer", "platform", "AI", "reviewer", "QA", "contest", "research", "paper", "data", "excel", "writer", "copy", "summary", "designer", "UI", "party",
         "CAD", "3D", "engineer", "tutor", "exam", "support", "supports", "help desk", "marketer", "SEO", "planner", "meeting", "trip", "tax", "taxi", "sales", "cloud", "release",
         "ops", "math", "lab", "label", "translator", "i18n", "assistant", "The", "개발자", "검토", "논문", "분석", "글을", "편집자", "디자이너", "설계", "과외", "상담사", "홍보",
         "일정", "세무사", "서버", "물리", "통역", "도우미")


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 — 프런트 판정은 node 로 부른다")
    return node


def _corpus() -> list[dict[str, str]]:
    agents = [{"name": name, "id": agent_id, "description": text} for name, agent_id, text, *_ in ROLE_CASES]
    agents += [{"name": f"{a} {b}"} for a, b in itertools.product(WORDS, repeat=2)]
    agents += [{"name": "Ada", "id": f"{a}_{b}".lower().replace(" ", "_")} for a, b in zip(WORDS, WORDS[7:])]
    agents += [{"name": "Ada", "description": f"{a}, {b} and {c}"} for a, b, c in zip(WORDS, WORDS[5:], WORDS[11:])]
    return agents


# 화면이 차례로 만드는 에이전트 - 같은 일을 하는 열넷, 역할이 다른 셋, 얼굴이나 머리를 고른 다섯
CREATIONS = [{"name": f"Reviewer {n}", "id": f"reviewer_{n}"} for n in range(14)] + [
    {"name": "Blog writer"}, {"name": "Writer"}, {"name": "Ada"},
    {"name": "Writer", "profileIcon": "flask"}, {"name": "Writer", "profileIcon": "no-such-icon", "profileColor": "teal"},
    {"name": "Writer", "profileHead": "egg"}, {"name": "Writer", "profileHead": "no-such-head"}, {"name": "Writer", "profileIcon": "hearts"},
]
# 서버가 옛 이름을 옮긴 뒤 화면이 받는 얼굴 - 이 판이 모르는 이름도 온다
SAVED = [{"icon": "hearts", "color": "teal", "head": "egg"}, {"icon": "pen", "color": "teal"}, {"icon": "astronaut", "color": "teal", "head": "cat"},
         {"icon": "pen", "color": "chartreuse", "head": "cat"}, {"icon": "hearts", "color": "chartreuse"}, {"icon": "pen", "color": "teal", "head": "no-such-head"}, {}]


@pytest.fixture(scope="module")
def screen(tmp_path_factory) -> dict:
    work = tmp_path_factory.mktemp("agent-faces")
    (work / "runner.mjs").write_text(RUNNER, encoding="utf-8")
    (work / "calls.json").write_text(json.dumps({"agents": _corpus(), "creations": CREATIONS, "saved": SAVED}, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run([_node(), str(work / "runner.mjs"), str(FACES_JS), str(work / "calls.json")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


# ── 역할 ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name, agent_id, description, role, why", ROLE_CASES, ids=[f"{c[0] or 'empty'}-{c[1]}-{c[2][:18]}".strip("-") for c in ROLE_CASES])
def test_the_role_is_the_work_the_words_name(name, agent_id, description, role, why):
    assert faces.role_of(name, agent_id, description) == role, why


def test_every_role_can_be_named_in_english_and_in_korean():
    """역할마다 제 낱말 하나로 그 역할이 나온다 - 표에만 있고 어떤 이름으로도 고를 수 없는 역할이 없다."""
    named = {"code": ("Developer", "개발자"), "review": ("Reviewer", "검토자"), "research": ("Researcher", "연구원"), "chart": ("Analyst", "분석가"), "pen": ("Writer", "작가"),
             "palette": ("Designer", "디자이너"), "compass": ("Mechanical engineer", "엔지니어"), "book": ("Teacher", "선생님"), "chat": ("Support", "상담사"), "megaphone": ("Marketer", "마케터"),
             "calendar": ("Planner", "기획자"), "briefcase": ("Accountant", "회계사"), "server": ("Operations", "운영"), "flask": ("Physicist", "과학자"), "globe": ("Translator", "번역가")}
    assert set(named) == set(faces.ROLES) - {"bot"}
    wrong = {word: (faces.role_of(word), role) for role, words in named.items() for word in words if faces.role_of(word) != role}
    assert not wrong, wrong


def test_values_that_are_not_text_name_no_work():
    for value in (None, 7, ["Reviewer"], {"name": "Reviewer"}, True):
        assert faces.role_of(value, None, value) == "bot", value


def _made(count: int) -> list[faces.Face]:
    """같은 일을 하는 에이전트를 차례로 만들며 앞서 만든 얼굴을 피한다."""
    made: list[faces.Face] = []
    for n in range(count):
        made.append(faces.choose(f"Reviewer {n}", f"reviewer_{n}", "", taken=made))
    return made


def _round(names: tuple[str, ...], first: str, count: int) -> list[str]:
    return [names[(names.index(first) + n) % len(names)] for n in range(count)]


# ── 색 ────────────────────────────────────────────────────────────────
def test_agents_that_do_the_same_work_stay_apart_by_color():
    """같은 역할이 이미 그 색이면 다음 색이다 - 열까지 모두 다르고, 다 찼으면 역할의 처음 색으로 돌아온다. 다른 역할의 같은 색은 피하지 않는다."""
    made = _made(11)
    assert {face["icon"] for face in made} == {"review"}
    assert [face["color"] for face in made] == _round(faces.COLORS, faces.ROLES["review"][0], 11)
    assert faces.choose("Release engineer", "ops", "", taken=made)["color"] == "blue", "다른 역할의 파랑까지 피했다"


# ── 머리 ──────────────────────────────────────────────────────────────
def test_agents_stand_apart_by_head_whatever_they_do():
    """머리는 다른 에이전트가 가장 적게 쓴 것이다 - 열둘까지 모두 다르고, 그 뒤로도 고르게 돌아간다. 하는 일이 달라도 센다(색과 다른 점)."""
    made = _made(26)
    assert [face["head"] for face in made] == _round(faces.HEADS, faces.ROLES["review"][1], 26)
    left = next(head for head in faces.HEADS if head not in {face["head"] for face in made[:11]})
    assert faces.choose("Release engineer", "ops", "", taken=made[:11]) == {"icon": "server", "color": "blue", "head": left}
    assert [faces.choose("", "", "", icon=role)["head"] for role in faces.ROLES] == [facts[1] for facts in faces.ROLES.values()], "처음 머리로 시작하지 않는 역할이 있다"


def test_what_is_given_is_kept_and_only_the_empty_parts_are_chosen():
    assert faces.choose("Writer", "w", "", icon="flask") == {"icon": "flask", "color": "teal", "head": "port"}
    assert faces.choose("Writer", "w", "", color="violet") == {"icon": "pen", "color": "violet", "head": "band"}
    assert faces.choose("Writer", "w", "", head="egg") == {"icon": "pen", "color": "amber", "head": "egg"}
    assert faces.choose("Writer", "w", "", icon="hearts") == {"icon": "hearts", "color": "white", "head": "classic"}
    mine = {"icon": "flask", "color": "violet", "head": "cat"}
    assert faces.choose("Writer", "w", "", **mine, taken=[mine]) == mine, "사람이 고른 것을 바꿨다"


def test_the_face_of_an_agent_nobody_picked_for_stays_the_same():
    """고른 얼굴이 없는 에이전트의 색과 머리는 id 가 정한다 - 읽을 때마다 같고, 이름을 고쳐도 몸은 남는다."""
    doc = {"id": "reviewer", "name": "Reviewer"}
    assert faces.unsaved(doc) == faces.unsaved(dict(doc)) and faces.unsaved(doc)["icon"] == "review"
    assert faces.unsaved({**doc, "name": "Writer"}) == {**faces.unsaved(doc), "icon": "pen"}
    bodies = {(face["color"], face["head"]) for face in (faces.unsaved({"id": f"agent_{n}"}) for n in range(2000))}
    assert bodies == set(itertools.product(faces.COLORS, faces.HEADS)), "색과 머리 몇은 어느 id 로도 함께 나오지 않는다"
    assert faces.unsaved({}) == faces.unsaved({"id": None}) and faces.unsaved({})["icon"] == "bot"


def test_the_face_made_with_the_agent_is_read_from_its_document():
    doc = {"id": "reviewer", "name": "Reviewer", "profileIcon": "flask", "profileColor": "rose", "profileHead": "egg"}
    whole, by_id = faces.unsaved(doc), faces.unsaved({"id": "reviewer"})
    assert whole == {"icon": "flask", "color": "rose", "head": "egg"} and by_id["head"] != "egg"
    assert faces.unsaved({**doc, "profileColor": "chartreuse"}) == {**whole, "color": by_id["color"]}
    assert faces.unsaved({**doc, "profileHead": "no-such-head"}) == {**whole, "head": by_id["head"]}
    assert faces.unsaved({key: value for key, value in doc.items() if key != "profileHead"}) == {**whole, "head": by_id["head"]}, "머리를 고르기 전에 만든 에이전트"
    assert faces.unsaved({**doc, "profileIcon": "search"}) == {**whole, "icon": "review"}, "문서의 얼굴은 지금 이름만 받는다"
    assert faces.unsaved({**doc, "profileIcon": ["flask"], "profileColor": None, "profileHead": ["egg"]}) == {**by_id, "icon": "review"}


# ── 옛 이름 ───────────────────────────────────────────────────────────
def test_every_old_icon_reads_as_a_role_of_today():
    assert len(faces.OLD_ICONS) >= 19 and set(faces.OLD_ICONS.values()) <= set(faces.ROLES)
    assert not set(faces.OLD_ICONS) & faces.FACES, "지금의 얼굴 이름을 옛 이름으로도 옮긴다 - 고른 얼굴이 저장한 뒤에 바뀐다"
    for old, role in faces.OLD_ICONS.items():
        assert faces.shown(old, "teal") == {"icon": role, "color": "teal", "head": "classic"}, old
        assert faces.shown(old, "chartreuse") == {"icon": role, "color": faces.ROLES[role][0], "head": "classic"}, old


def test_a_saved_face_reads_as_it_was_picked():
    """머리를 고르기 전에 저장한 얼굴은 그때의 머리(classic)로 남는다 - 모르는 이름만 기본으로 읽는다."""
    for icon, head in itertools.product(faces.FACES, faces.HEADS):
        assert faces.shown(icon, "violet", head) == {"icon": icon, "color": "violet", "head": head}
    assert faces.shown("pen", "teal") == faces.shown("pen", "teal", "no-such-head") == {"icon": "pen", "color": "teal", "head": "classic"}
    plain = {"icon": "bot", "color": "white", "head": "classic"}
    assert faces.shown("no-such-icon", None) == faces.shown(["pen"], ["teal"], ["egg"]) == plain


# ── 화면 쪽과 같은 표 ──────────────────────────────────────────────────
def test_the_screen_holds_the_same_heads_colors_roles_and_words(screen):
    assert [name for name, _shown in screen["heads"]] == list(faces.HEADS) and len(faces.HEADS) == 12
    assert [name for name, _hex in screen["colors"]] == list(faces.COLORS)
    assert [(r["id"], r["color"], r["head"], r.get("en", ""), r.get("ko", "")) for r in screen["roles"]] == [(role, *facts) for role, facts in faces.ROLES.items()]
    assert [face["id"] for face in screen["faces"]] == [*faces.ROLES, *faces.MORE_FACES] and len(faces.FACES) == 64


def test_every_choice_can_be_told_apart(screen):
    """고르는 창의 단추는 그림뿐이라 이름과 꼴이 저마다 달라야 한다."""
    for names in ([name for _id, name in screen["heads"]], [face["name"] for face in screen["faces"]]):
        assert len(set(names)) == len(names), f"이름이 같은 것이 있다: {names}"
    eyes = [face["eyes"] for face in screen["faces"]]
    assert len({json.dumps(one, sort_keys=True) for one in eyes}) == len(eyes), "꼴이 같은 얼굴이 있다"
    assert all(one.get("line") or one.get("fill") for one in eyes), "눈이 없는 얼굴이 있다"
    assert all(one.get("weight") for one in eyes if one.get("line")), "굵기 없는 획은 그려지지 않는다"


def test_the_screen_reads_a_saved_face_as_the_server_does(screen):
    assert screen["shown"] == [faces.shown(face.get("icon"), face.get("color"), face.get("head")) for face in SAVED]


def test_the_screen_picks_the_role_the_server_picks(screen):
    corpus = _corpus()
    assert len(corpus) > 3000
    server = [faces.role_of(a.get("name", ""), a.get("id", ""), a.get("description", "")) for a in corpus]
    differ = [(a, js, py) for a, js, py in zip(corpus, screen["picked"], server) if js != py]
    assert not differ, f"만들기 전과 뒤의 얼굴이 다르다({len(differ)}): {differ[:5]}"
    assert set(server) == set(faces.ROLES), "맞대 본 이름이 모든 역할을 지나지 않는다"


def test_the_screen_gives_new_agents_the_face_the_server_gives(screen):
    taken: list[dict[str, str]] = []
    for agent, drawn in zip(CREATIONS, screen["created"], strict=True):
        given = {part: agent.get(key) for part, key in (("icon", "profileIcon"), ("color", "profileColor"), ("head", "profileHead"))}
        known = {"icon": faces.FACES, "color": faces.COLORS, "head": faces.HEADS}
        saved = faces.choose(agent["name"], agent.get("id", ""), "", taken=taken, **{part: name if name in known[part] else None for part, name in given.items()})
        assert drawn == saved, agent
        taken.append(saved)


def test_a_new_agent_starts_in_the_body_the_others_use_least(screen):
    """New agent 창의 몸 - 이름을 적는 동안 바뀌지 않게 역할이 아니라 덜 쓰인 색과 머리로 시작한다. 사진 얼굴 · 되돌린 얼굴은 세지 않는다."""
    first = {"color": "white", "head": "classic"}
    assert screen["free"] == [first, {"color": "gray", "head": "cat"}, first, {"color": "rose", "head": "egg"}, first]


def test_every_head_has_a_seat_for_the_face_in_its_glass(screen):
    """얼굴은 머리마다 제 유리의 가운데에 선다. 유리가 좁은 머리에서 다 들어가지 않는 얼굴만 줄고, 작은 얼굴을 키울 때도 그 크기를 넘지 않는다."""
    assert list(screen["seats"]) == list(faces.HEADS)
    for head, seat in screen["seats"].items():
        assert all(35 <= at <= 65 for at in seat["at"]) and 0.9 <= seat["size"] <= 1, head
        assert set(seat["tight"]) <= faces.FACES, f"{head}: 없는 얼굴의 자리가 남았다"
        assert all(1 <= room < 1.33 for room in seat["tight"].values()), head
    port = screen["seats"]["port"]
    free, tight, large = screen["seat"]
    assert free == {"at": port["at"], "zoom": pytest.approx(1.32 * port["size"])}
    assert tight == {"at": port["at"], "zoom": port["tight"]["book"]}
    assert large["zoom"] == pytest.approx(1.08 * port["size"]) and large["zoom"] < tight["zoom"]


def test_small_faces_have_bolder_and_larger_eyes(screen):
    fit = screen["fit"]
    assert all(bold >= 1 and 1 <= zoom <= 1.4 for bold, zoom in fit)
    assert fit == sorted(fit, reverse=True), "얼굴이 커질수록 눈이 가늘고 작아져야 한다"
    assert fit[0][0] > fit[-1][0] and fit[0][1] > fit[-1][1]


# ── 머리의 그림 ────────────────────────────────────────────────────────
def test_every_head_has_one_picture_per_color_with_a_clear_background():
    """머리와 색마다 WebP 하나 - 256px 정사각이고 바탕이 비친다(판 없이 바탕에 바로 서는 얼굴이다). 표에 없는 그림은 남지 않는다."""
    files = {path.name: path.read_bytes() for path in PICTURES.iterdir()}
    assert set(files) == {f"{head}-{color}.webp" for head, color in itertools.product(faces.HEADS, faces.COLORS)}
    for name, data in files.items():
        assert data[:4] == b"RIFF" and data[8:16] == b"WEBPVP8X" and int.from_bytes(data[4:8], "little") == len(data) - 8, name
        assert data[20] & 0x10, f"{name}: 투명도가 없는 그림이다"
        assert (1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")) == (256, 256), name
        assert len(data) <= 12 * 1024, f"{name}: 머리 하나가 {len(data)}바이트다 - 목록 하나가 여러 장을 받는다"
    assert len(set(files.values())) == len(files), "같은 그림이 두 이름으로 있다"
