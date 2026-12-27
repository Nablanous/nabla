from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from backend import agent_faces, agent_pictures, connection_keys, roster
from backend.main import create_app

import _pictures as pic
from _agent_specs import base_doc, make_world

ICON = {"icon": "hearts", "color": "teal", "head": "egg"}
PHOTO = {"image": pic.data_url(pic.png())}
AUTOMATIC = agent_faces.unsaved({"id": "reviewer", "name": "Reviewer"})          # 고르기 전의 얼굴 - 이름의 역할(review)과 id 로 정한 색 · 머리(D769 · D856)


@pytest.fixture
def client(tmp_path, monkeypatch):
    make_world(tmp_path, monkeypatch)
    _make_reviewer()
    with TestClient(create_app()) as c:
        yield c


def _make_reviewer():
    roster.save_agent(base_doc("reviewer", "claude-code", name="Reviewer",
                               provenance={"source": "form", "origin": "Agent Hub", "made_as": roster.CUSTOM}))


def _put(client, agent, body):
    return client.put(f"/api/registry/roster/{agent}/picture", json=body)


def _listed(client, agent="reviewer"):
    return client.get("/api/registry/agent-pictures").json().get(agent)


@pytest.mark.parametrize("picture", [ICON, PHOTO])
def test_a_chosen_picture_is_listed_until_it_is_reset(client, picture):
    assert AUTOMATIC["icon"] == "review" and AUTOMATIC != ICON
    assert client.get("/api/registry/agent-pictures").json() == {"reviewer": AUTOMATIC}      # 고르지 않아도 얼굴이 있다
    saved = _put(client, "reviewer", {"picture": picture})
    assert saved.status_code == 200 and saved.json() == {"id": "reviewer", "picture": picture}
    assert client.get("/api/registry/agent-pictures").json() == {"reviewer": picture}
    assert _put(client, "reviewer", {"picture": None}).json() == {"id": "reviewer", "picture": None}
    assert _listed(client) == AUTOMATIC


@pytest.mark.parametrize("saved, drawn", [
    ({"icon": "search", "color": "teal"}, {"icon": "research", "color": "teal"}),
    ({"icon": "git-branch", "color": "violet"}, {"icon": "code", "color": "violet"}),
    ({"icon": "star", "color": "gray"}, {"icon": "bot", "color": "gray"}),
    ({"icon": "no-such-icon", "color": "blue"}, {"icon": "bot", "color": "blue"}),
    ({"icon": "pen", "color": "chartreuse"}, {"icon": "pen", "color": "amber"}),           # 모르는 색은 그 역할의 색이다
    ({"icon": "pen", "color": "blue", "head": "no-such-head"}, {"icon": "pen", "color": "blue"}),
])
def test_a_face_saved_under_an_old_name_reads_as_todays_face(client, saved, drawn):
    """옛 화면이 저장한 아이콘 이름은 파일을 다시 쓰지 않고 읽을 때 옮긴다(D769). 머리를 고르기 전에 저장한 얼굴은 그때의 머리로 남는다(D856)."""
    assert _put(client, "reviewer", {"picture": saved}).status_code == 200
    assert _listed(client) == {**drawn, "head": "classic"}
    assert agent_pictures.read("reviewer") == saved


def test_the_picture_stays_out_of_the_agent_file_and_of_what_agents_read(client):
    _put(client, "reviewer", {"picture": PHOTO})
    row = next(row for row in client.get("/api/registry/roster").json() if row["id"] == "reviewer")
    assert "picture" not in row
    assert client.post("/api/registry/roster", json={**row, "description": "Reads every diff"}).status_code == 200
    assert "picture" not in roster.get_agent("reviewer")
    assert "picture" not in client.get("/api/registry/roster/reviewer").json()
    assert PHOTO["image"] not in client.get("/api/registry/roster/reviewer/profile").text
    assert not any(route.template == "/api/registry/agent-pictures" for route in connection_keys.ROUTES)
    assert _listed(client) == PHOTO


@pytest.mark.parametrize("body", [
    {"picture": {"image": "https://example.invalid/face.png"}},
    {"picture": {"image": "data:image/svg+xml;base64,PHN2Zy8+"}},
    {"picture": {"image": pic.data_url(pic.png(8, 8) + b"\x00" * agent_pictures.IMAGE_BYTES)}},
    {"picture": {"icon": "research"}},
    {"picture": {"icon": "research", "head": "egg"}},
    {"picture": {"icon": "research", "color": "url(https://example.invalid)"}},
    {"picture": {**ICON, "head": "../egg"}},
    {"picture": {**ICON, "hat": "egg"}},
    {"picture": {**ICON, **PHOTO}},
    {"picture": "research"},
    {"picture": ICON, "name": "Reviewer"},
    {},
])
def test_anything_else_is_refused_and_the_old_picture_stays(client, body):
    _put(client, "reviewer", {"picture": ICON})
    assert _put(client, "reviewer", body).status_code == 400
    assert _listed(client) == ICON


def test_only_a_specialized_agent_takes_a_picture(client):
    assert _put(client, "codex", {"picture": ICON}).status_code == 400
    assert _put(client, "nobody", {"picture": ICON}).status_code == 404
    assert _listed(client, "codex") is None                                                  # 기본 에이전트의 얼굴은 로고라 목록에 없다


def test_an_agent_made_with_a_studio_form_takes_the_face_the_form_sends(client):
    """폼은 만들자마자 고른 얼굴을 보낸다 - 거절하면 새 에이전트마다 빨간 알림이 뜬다."""
    roster.save_agent(base_doc("stock", "opencode", name="Stock checker",
                               provenance={"source": "form", "origin": "studio opencode · primary", "made_as": roster.BASE}))
    assert _put(client, "stock", {"picture": ICON}).status_code == 200
    assert _listed(client, "stock") == ICON


def test_a_deleted_agent_leaves_no_face_behind(client):
    _put(client, "reviewer", {"picture": ICON})
    assert client.delete("/api/registry/roster/reviewer").status_code == 200
    agent_pictures.save("ghost", ICON)
    assert client.get("/api/registry/agent-pictures").json() == {}
    _make_reviewer()
    assert _listed(client) == AUTOMATIC


def test_a_hand_edited_file_reads_as_the_automatic_face(client, tmp_path):
    _put(client, "reviewer", {"picture": ICON})
    path = next(tmp_path.rglob("config/agent-pictures/reviewer.json"))
    for text in ("{", '{"image": "https://example.invalid/face.png"}'):
        path.write_text(text, encoding="utf-8")
        assert _listed(client) == AUTOMATIC
