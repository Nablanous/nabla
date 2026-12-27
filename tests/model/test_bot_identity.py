"""봇 대화의 화자 신원(D593) - 규칙(`backend/bot_identity.py`)과 저장 쪽(`backend/bot_callers.py`)을 서버 앱 없이 잰다.

연결 하나를 나눠 쓰는 봇(Grok Bot 의 Nablanous PM · Marlow PM …)이 저마다의 이름 · 그림으로 서는가, 그림은 받을 수 있는 꼴 · 크기만 받고 내용 주소로 한 번만 쓰는가,
봇이 사람 · Nabla · 다른 연결의 봇 행세를 못 하는가, clientInfo 는 너그럽게 읽는가. 라우트 · 화면은 `tests/surface/test_chat_operate_api.py` 와 node 시험이 잰다.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

import _pictures as pic
from backend import bot_callers, bot_identity, reports, sessions, tasks
from backend.bot_identity import CallerError

T0 = datetime(2026, 11, 6, 9, 0, 0, tzinfo=timezone.utc)
FACE = pic.data_url(pic.png())
# 사용자에게 보이는 문장은 상수를 import 하지 않고 글자 그대로 적는다 - 문장이 바뀌면 이 시험이 알린다
AVATAR_HINT = ("caller.avatar must be a data: URL of a PNG, JPEG or WebP picture (data:image/png;base64,...), at most 256 KB and 1024 pixels a side. "
               "Nabla does not fetch https addresses")
TAKEN = "caller.name is the name of a bot on another connection. Pick your own name"
UNKNOWN_ID = "Nabla does not know this caller.id yet. Send caller.name (and caller.avatar) with it once"


@pytest.fixture
def small_caps():
    """등록부 · 그림 폴더의 상한을 둘로 줄인다(끝나면 되돌린다)."""
    saved = (bot_callers.CALLERS_MAX, bot_callers.AVATARS_MAX, bot_callers._now)
    bot_callers.CALLERS_MAX = bot_callers.AVATARS_MAX = 2
    yield
    bot_callers.CALLERS_MAX, bot_callers.AVATARS_MAX, bot_callers._now = saved


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    bot_callers._URLS.clear()
    return tmp_path


def connection(conn_id: str = "grok-bot", *, agent_name: str | None = "Grok Bot", service: str = "grok-bot") -> dict:
    tasks.put_connection(conn_id, {"kind": "personal", "service": service, "can": {"chat_operate": True}, "allow": {"agents": ["codex"]}})
    if agent_name:
        reports.put_agent(f"{conn_id}-agent", {"name": agent_name, "service": service, "connection": conn_id, "duties": []}, now=T0)
    return tasks.get_connection(conn_id)


# ── 이름 · id ──────────────────────────────────────────────────────────────────────────────
def test_names_are_one_visible_line_and_never_a_name_nabla_uses_for_people_or_itself():
    assert bot_identity.clean_name("  Nablanous PM ") == "Nablanous PM"
    assert bot_identity.clean_name("나블라 PM 🤖") == "나블라 PM 🤖"
    for bad in ("", "   ", "x" * 81, "two\nlines", "tab\there", "right" + chr(0x202E) + "left", "zero" + chr(0x200B) + "width", 7, None):
        with pytest.raises(CallerError, match="caller.name is one line"):
            bot_identity.clean_name(bad)
    for taken in ("You", " nabla ", "DEL", "the  owner", "Ｙｏｕ"):        # 대소문자 · 공백 · 전각까지 접어 견준다
        with pytest.raises(CallerError, match="for people or for itself"):
            bot_identity.clean_name(taken)


def test_an_id_derived_from_a_name_is_stable_readable_and_distinct_even_for_names_without_latin_letters():
    a, b = bot_identity.derived_id("Nablanous PM"), bot_identity.derived_id("nablanous   pm")
    assert a == b and a.startswith("nablanous-pm-") and bot_identity.valid_id(a)
    ko1, ko2 = bot_identity.derived_id("나블라 PM"), bot_identity.derived_id("제이집 PM")
    assert ko1 != ko2 and ko1.startswith("pm-") and ko2.startswith("pm-")
    assert bot_identity.derived_id("나블라").startswith("bot-") and bot_identity.valid_id(bot_identity.derived_id("x" * 80))


# ── 그림 ────────────────────────────────────────────────────────────────────────────────────
def test_picture_sizes_are_read_from_the_file_head_for_png_jpeg_and_all_three_webp_kinds():
    assert bot_identity.sniff(pic.png(40, 30)) == ("image/png", (40, 30))
    assert bot_identity.sniff(pic.jpeg_head(320, 200)) == ("image/jpeg", (320, 200))
    assert bot_identity.sniff(pic.webp_lossless_head(64, 48)) == ("image/webp", (64, 48))
    assert bot_identity.sniff(pic.webp_extended_head(512, 256)) == ("image/webp", (512, 256))
    assert bot_identity.sniff(pic.webp_lossy_head(100, 80)) == ("image/webp", (100, 80))
    assert bot_identity.sniff(b"<svg xmlns='http://www.w3.org/2000/svg'/>") == (None, None)
    assert bot_identity.sniff(b"\xff\xd8\xff\xda\x00\x02") == ("image/jpeg", None)        # 스캔이 크기보다 먼저 - 크기를 모른다


def test_only_small_png_jpeg_and_webp_data_urls_are_pictures():
    assert bot_identity.decode_avatar(FACE)[0] == "image/png"
    assert bot_identity.decode_avatar(pic.data_url(pic.jpeg_head(64, 64), "image/jpg"))[0] == "image/jpeg"   # 흔한 잘못 이름도 읽는다
    assert bot_identity.decode_avatar(pic.data_url(pic.webp_lossless_head(64, 64), "image/webp"))[0] == "image/webp"
    refused = [
        "https://example.invalid/face.png",                                              # 바깥 주소는 가져오지 않는다
        pic.data_url(b"<svg xmlns='http://www.w3.org/2000/svg'><script>x()</script></svg>", "image/svg+xml"),
        pic.data_url(pic.png(), "image/jpeg"),                                            # 이름과 바이트가 다른 꼴
        pic.data_url(pic.png_head(4096, 4096)),                                           # 작은 파일 · 거대한 그림
        pic.data_url(pic.png_head(1025, 10)),
        pic.data_url(pic.png(8, 8) + b"\x00" * (256 * 1024)),                             # 바이트 상한
        "data:image/png;base64,***",
        "data:image/png;charset=utf-8;base64," + FACE.split(",", 1)[1],
        "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
        "",
        None,
    ]
    for value in refused:
        with pytest.raises(CallerError) as caught:
            bot_identity.decode_avatar(value)
        assert str(caught.value) == AVATAR_HINT
    assert bot_identity.decode_avatar(pic.data_url(pic.png_head(1024, 1)))[0] == "image/png"   # 경계 안


def test_the_caller_field_is_strict_but_a_client_info_identity_is_read_leniently():
    claim = bot_identity.parse({"id": "nablanous-pm", "name": "Nablanous PM", "avatar": FACE})
    assert (claim.id, claim.name, claim.avatar[0], claim.lenient) == ("nablanous-pm", "Nablanous PM", "image/png", False)
    assert bot_identity.parse({"id": "nablanous-pm"}).avatar is bot_identity.MISSING
    assert bot_identity.parse({"name": "Marlow PM", "avatar": None}).avatar is None
    for bad, hint in (({}, "caller holds"), ({"name": "x", "email": "y"}, "caller holds"), ("Nablanous PM", "caller holds"),
                      ({"id": "Bad Id"}, "caller.id is"), ({"avatar": FACE}, "caller needs a name"), ({"name": "You"}, "for people"),
                      ({"name": "Marlow PM", "avatar": "https://example.invalid/a.png"}, "caller.avatar must be")):
        with pytest.raises(CallerError, match=hint):
            bot_identity.parse(bad)
    # clientInfo 에서 온 것은 막지 않는다 - 틀린 신원은 없는 것, 틀린 그림만 버린다
    assert bot_identity.parse({"name": "You"}, lenient=True) is None
    kept = bot_identity.parse({"name": "Marlow PM", "avatar": "https://example.invalid/a.png"}, lenient=True)
    assert kept.name == "Marlow PM" and kept.avatar is bot_identity.MISSING and kept.lenient
    # 인자가 이긴다
    assert bot_identity.claim_of({"name": "Nablanous PM"}, {"name": "Marlow PM"}).name == "Nablanous PM"
    assert bot_identity.claim_of(None, {"name": "Marlow PM"}).lenient is True
    assert bot_identity.claim_of(None, None) is None


def test_client_info_gives_an_identity_only_with_a_title_and_takes_a_data_picture_from_its_icons():
    assert bot_identity.from_client_info({"name": "claude-ai", "version": "1.0"}) is None        # 프로그램 이름은 표시 이름이 아니다
    assert bot_identity.from_client_info({"name": "x", "title": "You"}) is None
    assert bot_identity.from_client_info("Nablanous PM") is None
    dark = pic.data_url(pic.png(rgb=(0, 0, 0)))
    info = {"name": "grok-bot", "title": "Nablanous PM", "version": "3",
            "icons": [{"src": "https://example.invalid/pm.png", "mimeType": "image/png"}, {"src": dark, "theme": "dark"},
                      {"src": FACE, "sizes": ["64x64"]}, "not an icon"]}
    assert bot_identity.from_client_info(info) == {"name": "Nablanous PM", "avatar": FACE}       # 밝은 판의 data: 그림 먼저
    assert bot_identity.from_client_info({**info, "icons": [{"src": dark, "theme": "dark"}]}) == {"name": "Nablanous PM", "avatar": dark}
    assert bot_identity.from_client_info({"title": "Marlow PM", "icons": [{"src": "https://example.invalid/a.png"}]}) == {"name": "Marlow PM"}


def test_the_session_document_rules_match_the_identity_rules():
    assert sessions._CALLER_ID == bot_identity.ID_PATTERN
    assert sessions._AVATAR_REF.replace("[0-9a-f]{64}", "([0-9a-f]{64})") == bot_identity.REF_PATTERN
    assert sessions.OPERATOR_NAME_MAX == bot_identity.NAME_CHARS == reports.AGENT_NAME_CHARS


# ── 등록부 · 그림 저장 ─────────────────────────────────────────────────────────────────────────
def test_a_bot_registers_its_name_and_picture_once_and_then_speaks_with_its_id_alone(root):
    conn = connection()
    who = bot_callers.commit(conn, bot_identity.parse({"id": "nablanous-pm", "name": "Nablanous PM", "avatar": FACE}))
    digest = who["avatar"].split(":", 1)[1]
    assert who == {"id": "nablanous-pm", "name": "Nablanous PM", "avatar": "sha256:" + digest}
    stored = root / "inbox" / "avatars" / f"{digest}.png"
    assert stored.read_bytes() == bot_identity.decode_avatar(FACE)[1]
    registry = json.loads((root / "inbox" / "callers" / "grok-bot.json").read_text(encoding="utf-8"))
    assert registry["since"] == conn["created_at"] and registry["callers"]["nablanous-pm"]["avatar"] == who["avatar"]
    # 다음부터는 id 만 - 등록부의 이름 · 그림이 선다. 같은 그림은 한 번만 쓴다
    assert bot_callers.commit(conn, bot_identity.parse({"id": "nablanous-pm"})) == who
    again = bot_callers.commit(conn, bot_identity.parse({"id": "nablanous-pm", "name": "Nablanous PM", "avatar": FACE}))
    assert again == who and len(list((root / "inbox" / "avatars").iterdir())) == 1
    # 같은 연결의 다른 봇은 제 이름 · 그림으로 선다(id 없이 이름만 와도 등록부 id 를 얻는다)
    other = bot_callers.commit(conn, bot_identity.parse({"name": "Marlow PM", "avatar": pic.data_url(pic.png(rgb=(150, 90, 40)))}))
    assert other["name"] == "Marlow PM" and other["id"].startswith("marlow-pm-") and other["avatar"] != who["avatar"]
    # null 은 그림을 지운다, 모르는 id 는 400
    assert bot_callers.commit(conn, bot_identity.parse({"id": "nablanous-pm", "avatar": None})) == {"id": "nablanous-pm", "name": "Nablanous PM"}
    with pytest.raises(tasks.Invalid) as caught:
        bot_callers.commit(conn, bot_identity.parse({"id": "beacon-pm"}))
    assert str(caught.value) == UNKNOWN_ID


def test_a_bot_cannot_take_the_name_of_a_bot_on_another_connection_but_bots_sharing_one_connection_can(root):
    grok = connection("grok-bot", agent_name="Grok Bot")
    connection("dot-home", agent_name="dot", service="dot")
    with pytest.raises(tasks.Invalid) as caught:
        bot_callers.commit(grok, bot_identity.parse({"name": "DOT"}))
    assert str(caught.value) == TAKEN
    assert bot_callers.commit(grok, bot_identity.parse({"name": "Grok Bot"}))["name"] == "Grok Bot"     # 제 연결의 이름은 된다
    # clientInfo 에서 온 것은 막히면 버린다 - 그 지시는 연결의 이름으로 선다
    assert bot_callers.commit(grok, bot_identity.parse({"name": "dot"}, lenient=True)) is None
    assert bot_callers.commit(grok, bot_identity.parse({"id": "never-seen"}, lenient=True)) is None
    assert bot_callers.claim({"name": "Marlow PM"}, None).name == "Marlow PM"
    with pytest.raises(tasks.Invalid, match="caller.id is"):
        bot_callers.claim({"id": "Bad Id"}, None)


def test_the_registry_keeps_the_most_recent_bots_and_forgets_a_connection_made_again(root, small_caps):
    conn = connection()
    stamps = iter(["2026-11-06T09:00:01Z", "2026-11-06T09:00:02Z", "2026-11-06T09:00:03Z"])
    bot_callers._now = lambda: next(stamps)
    for name in ("Alpha PM", "Beta PM", "Gamma PM"):
        bot_callers.commit(conn, bot_identity.parse({"name": name}))
    assert sorted(e["name"] for e in bot_callers.read_registry(conn)["callers"].values()) == ["Beta PM", "Gamma PM"]
    # 같은 id 로 다시 만든 연결(만든 시각이 다르다)은 옛 등록부를 잇지 않는다
    assert bot_callers.read_registry({**conn, "created_at": "2026-12-01T00:00:00Z"})["callers"] == {}


def test_unreferenced_pictures_are_pruned_past_the_cap_and_registered_ones_stay(root, small_caps):
    conn = connection()
    keep = bot_callers.commit(conn, bot_identity.parse({"id": "keeper", "name": "Keeper", "avatar": pic.data_url(pic.png(rgb=(1, 2, 3)))}))
    for i in range(3):                       # 같은 봇이 그림을 바꾼다 - 앞 그림은 등록부가 더는 가리키지 않는다
        bot_callers.commit(conn, bot_identity.parse({"id": "changer", "name": "Changer", "avatar": pic.data_url(pic.png(rgb=(10 * i, 0, 0)))}))
    files = {p.stem for p in (root / "inbox" / "avatars").iterdir()}
    current = bot_callers.read_registry(conn)["callers"]["changer"]["avatar"]
    assert len(files) == 2 and keep["avatar"].split(":")[1] in files and current.split(":")[1] in files


def test_pictures_go_to_the_screen_as_data_urls_once_per_list_and_only_when_the_file_is_intact(root):
    conn = connection()
    who = bot_callers.commit(conn, bot_identity.parse({"id": "nablanous-pm", "name": "Nablanous PM", "avatar": FACE}))
    url = bot_callers.avatar_url(who["avatar"])
    assert url == FACE
    rows = [{"id": "a", "operator": {"id": "grok-bot", "caller": dict(who)}}, {"id": "b", "operator": {"id": "grok-bot", "caller": dict(who)}},
            {"id": "c"}, {"id": "d", "operator": {"id": "grok-bot", "caller": {"id": "x", "name": "X", "avatar": "sha256:" + "0" * 64}}}]
    out = bot_callers.with_faces(rows)
    assert out[0]["operator"]["caller"]["avatar_url"] == FACE and "avatar_url" not in out[1]["operator"]["caller"]
    assert out[0]["agent_service"] == out[1]["agent_service"] == "grok-bot"                    # 그 연결에 묶인 개인 에이전트의 서비스 - 줄에 단다
    assert out[0]["operator"] == {**rows[0]["operator"], "caller": {**who, "avatar_url": FACE}}  # operator 칸은 그림 말고는 문서 그대로
    assert out[2] == {"id": "c"} and "avatar_url" not in out[3]["operator"]["caller"]                    # 없는 그림은 싣지 않는다
    assert "avatar_url" not in rows[0]["operator"]["caller"]                                              # 받은 줄은 고치지 않는다
    doc = {"operator": {"caller": who}, "queue": [{"caller": who}], "messages": [{"caller": {"avatar": "not-a-ref"}}]}
    assert bot_callers.doc_avatars(doc) == {who["avatar"]: FACE}
    # 파일이 주소와 다르면(손으로 바꿔 넣었다) 싣지 않는다
    bot_callers._URLS.clear()
    path = root / "inbox" / "avatars" / (who["avatar"].split(":")[1] + ".png")
    path.write_bytes(pic.png(rgb=(1, 1, 1)))
    assert bot_callers.avatar_url(who["avatar"]) is None and bot_callers.avatar_url("sha256:nope") is None


def test_a_session_document_keeps_the_caller_on_bot_rows_and_drops_it_elsewhere():
    who = {"id": "nablanous-pm", "name": "Nablanous PM", "avatar": "sha256:" + "a" * 64}
    raw = {"id": "mcp-" + "a" * 20, "operator": {"kind": "connection", "id": "grok-bot", "service": "grok-bot", "name": "Grok Bot", "caller": who},
           "messages": [{"role": "user", "id": "q_1", "text": "Hi", "author": "conn:grok-bot", "caller": who},
                        {"role": "user", "id": "q_2", "text": "Me", "author": "usr_" + "0" * 32, "caller": who},
                        {"role": "user", "id": "q_3", "text": "Bad", "author": "conn:grok-bot", "caller": {"id": "Bad Id", "name": "x"}}],
           "queue": [{"id": "q_4", "author": "conn:grok-bot", "text": "Next", "at": "2026-11-06T09:00:00Z", "caller": {**who, "avatar": "https://x"}}],
           "running": {"id": "q_5", "author": "conn:grok-bot", "text": "Now", "at": "2026-11-06T09:00:00Z", "caller": who}}
    doc = sessions.sanitize_doc(raw)
    assert doc["operator"]["caller"] == who and doc["running"]["caller"] == who
    assert doc["queue"][0]["caller"] == {"id": "nablanous-pm", "name": "Nablanous PM"}          # 주소 꼴이 아닌 그림은 버린다
    assert [m.get("caller") for m in doc["messages"]] == [who, None, None]
    summary = sessions.summary(doc)
    assert summary["operator"]["caller"] == who


def test_the_face_service_is_the_bound_personal_agents_like_agent_hub_not_only_the_connections(root):
    # 이 PC 의 실제 Grok Bot 연결처럼 연결의 서비스는 사람이 적은 `grok` 이고 개인 에이전트의 서비스는 `grok-bot` 이다
    tasks.put_connection("grok-bot", {"kind": "personal", "service": "grok", "can": {"chat_operate": True}, "allow": {}})
    reports.put_agent("grok-bot-pa", {"name": "Grok Bot", "service": "grok-bot", "connection": "grok-bot", "duties": []}, now=T0)
    tasks.put_connection("odd-bot", {"kind": "personal", "service": "odd", "allow": {}})
    reports.put_agent("odd-bot-pa", {"name": "Odd", "service": "other", "connection": "odd-bot", "duties": []}, now=T0)
    tasks.put_connection("jason", {"kind": "personal", "service": "hermes", "allow": {}})
    reports.put_agent("jason", {"name": "Jason", "service": "hermes", "connection": "jason", "duties": []}, now=T0)
    assert bot_callers.agent_services() == {"grok-bot": "grok-bot", "jason": "hermes"}       # `other` 는 얼굴을 고르지 못한다 - 연결의 값으로 둔다
    rows = bot_callers.with_faces([{"id": "a", "operator": {"kind": "connection", "id": "grok-bot", "service": "grok"}},
                                   {"id": "b", "operator": {"kind": "connection", "id": "odd-bot", "service": "odd"}}, {"id": "c"}])
    assert [r.get("agent_service") for r in rows] == ["grok-bot", None, None]
