"""프로젝트의 사진(D813) - 올린 그림이 먼저, 없으면 그 폴더의 아이콘, 그것도 없으면 답에 없다(화면이 이름의 첫 글자로 그린다)."""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from backend import agent_pictures, connection_keys, project_pictures, projects
from backend.main import create_app

import _pictures as pic
from _agent_specs import make_world
from _git_template import copy_repo

RESOLVER = Path(__file__).resolve().parents[2] / "runtime" / "apps" / "server" / "src" / "project" / "ProjectFaviconResolver.ts"
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><path d="M0 0h1v1H0z"/></svg>'
PHOTO = {"image": pic.data_url(pic.png())}


@pytest.fixture
def client(tmp_path, monkeypatch):
    make_world(tmp_path, monkeypatch)
    project_pictures._found.clear()
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def folder(tmp_path):
    return copy_repo(tmp_path / "web-app", branch="main", message="Initial", author=("Project test", "project@example.test"), allow_empty=True)


@pytest.fixture
def project(client, folder):
    return projects.add_project(folder)["project_id"]


def _write(folder: Path, name: str, data: bytes | str) -> None:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode() if isinstance(data, str) else data)


def _listed(client) -> dict:
    project_pictures._found.clear()
    answer = client.get("/api/projects/pictures")
    assert answer.status_code == 200, answer.text
    return answer.json()


def _put(client, project, body):
    return client.put(f"/api/projects/{project}/picture", json=body)


def test_a_project_shows_its_own_icon_until_a_person_picks_a_picture(client, project, folder):
    assert _listed(client) == {}
    _write(folder, "public/favicon.svg", SVG)
    own = _listed(client)[project]
    assert own["chosen"] is False and own["image"].startswith("data:image/svg+xml;base64,")

    saved = _put(client, project, {"picture": PHOTO})
    assert saved.status_code == 200 and saved.json() == {"project_id": project, "picture": {**PHOTO, "chosen": True}}
    assert _listed(client) == {project: {**PHOTO, "chosen": True}}
    assert _put(client, project, {"picture": None}).json() == {"project_id": project, "picture": own}
    assert _listed(client) == {project: own}


def test_a_hidden_project_is_not_read(client, project, folder):
    _write(folder, "favicon.svg", SVG)
    projects.update_project(project, {"hidden": True})
    assert _listed(client) == {}


@pytest.mark.parametrize("body", [
    {}, None, {"picture": "logo.png"}, {"picture": {"image": "https://example.invalid/logo.png"}}, {"picture": {"icon": "code", "color": "teal"}},
    {"picture": {"image": "data:image/svg+xml;base64,PHN2Zy8+"}}, {"picture": PHOTO, "name": "web"},
    {"picture": {"image": pic.data_url(pic.png(8, 8) + b"\x00" * agent_pictures.IMAGE_BYTES)}},
])
def test_anything_but_a_small_picture_is_refused_and_the_old_one_stays(client, project, body):
    _put(client, project, {"picture": PHOTO})
    assert _put(client, project, body).status_code == 400
    assert _listed(client)[project]["image"] == PHOTO["image"]


def test_only_the_owner_of_a_known_project_changes_its_picture(client, project):
    assert _put(client, "nobody", {"picture": PHOTO}).status_code == 404
    assert not any("picture" in route.template for route in connection_keys.ROUTES)


@pytest.mark.parametrize("name, data, kind", [
    ("favicon.ico", b"\x00\x00\x01\x00\x01\x00" + b"\x00" * 40, "x-icon"), ("app/icon.png", pic.png(16, 16), "png"), ("assets/logo.svg", b"<?xml version='1.0'?>\n" + SVG, "svg+xml"),
    ("favicon.png", pic.jpeg_head(16, 16), "jpeg"),                      # 꼴은 이름이 아니라 내용이다
])
def test_the_kind_comes_from_the_content(folder, name, data, kind):
    _write(folder, name, data)
    assert project_pictures._search(str(folder)).startswith(f"data:image/{kind};base64,")


def test_the_first_usable_file_wins(folder):
    _write(folder, "favicon.ico", "<!doctype html><title>Not found</title>")
    _write(folder, "favicon.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * agent_pictures.IMAGE_BYTES)
    _write(folder, "public/favicon.png", pic.png(16, 16))
    _write(folder, "assets/logo.svg", SVG)
    assert project_pictures._search(str(folder)).startswith("data:image/png;base64,")


@pytest.mark.parametrize("page, source, icon", [
    ("index.html", '<head><link rel="stylesheet" href="/a.css"><link href="/brand/mark.svg?v=2" rel="icon"></head>', "public/brand/mark.svg"),
    ("src/index.html", "<link rel='shortcut icon' href='src/mark.svg'>", "src/mark.svg"),
    ("app/root.tsx", 'export const links = () => [{ rel: "preload", href: "/x.woff2" }, { rel: "icon", href: "/mark.svg" }]', "public/mark.svg"),
])
def test_an_icon_named_by_the_page_is_found(folder, page, source, icon):
    _write(folder, page, source)
    _write(folder, icon, SVG)
    assert project_pictures._search(str(folder)).startswith("data:image/svg+xml")


@pytest.mark.parametrize("href", ["../outside.svg", "https://example.invalid/a.svg", "//example.invalid/share/a.svg", "\\\\example.invalid\\share\\a.svg", "C:/outside.svg", "con", "/", ""])
def test_a_page_cannot_name_a_file_outside_the_folder(folder, monkeypatch, href):
    _write(folder.parent, "outside.svg", SVG)
    _write(folder, "index.html", f'<link rel="icon" href="{href}">')
    asked = []
    real = os.lstat
    monkeypatch.setattr(project_pictures.os, "lstat", lambda path, **kw: (asked.append(str(path)), real(path, **kw))[1])
    assert project_pictures._search(str(folder)) is None
    assert asked and all(Path(path).is_relative_to(folder) and ".." not in Path(path).parts for path in asked)


def test_a_link_in_the_folder_is_not_followed(folder, tmp_path):
    outside = tmp_path / "outside"
    _write(outside, "favicon.svg", SVG)
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(folder / "public"))
    else:
        (folder / "public").symlink_to(outside, target_is_directory=True)
        (folder / "favicon.svg").symlink_to(outside / "favicon.svg")
    assert (folder / "public" / "favicon.svg").is_file()
    assert project_pictures._search(str(folder)) is None


def test_an_answer_is_kept_for_a_while(folder, monkeypatch):
    now, searched = [100.0], []
    monkeypatch.setattr(project_pictures.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(project_pictures, "_search", lambda path: searched.append(path) or (None if len(searched) == 1 else "data:,x"))
    project_pictures._found.clear()
    assert [project_pictures.found(str(folder)) for _ in range(2)] == [None, None]
    now[0] += project_pictures.MISSING_SECONDS
    assert [project_pictures.found(str(folder)) for _ in range(2)] == ["data:,x", "data:,x"]
    now[0] += project_pictures.MISSING_SECONDS
    assert project_pictures.found(str(folder)) == "data:,x" and len(searched) == 2


def test_the_places_are_the_ones_chat_looks_in():
    source = RESOLVER.read_text(encoding="utf-8")
    listed = lambda name: re.findall(r'"([^"]+)"', source.split(f"const {name} = [", 1)[1].split("]", 1)[0])  # noqa: E731
    assert [name for name in listed("FAVICON_CANDIDATES") if not name.endswith(".icns")] == list(project_pictures.ICONS)
    assert listed("ICON_SOURCE_FILES") == list(project_pictures.PAGES)
