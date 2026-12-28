"""문서 미리보기의 한중일 글꼴(D875) - 이 PC 의 브라우저는 이 PC 의 글꼴을, 다른 기기는 한 번 받은 Noto 를 받는다."""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from backend import preview_fonts
from backend.preview_fonts import Face

REPO = Path(__file__).resolve().parents[2]
NOTO = b"OTTO" + b"noto" * 50
NAME = "NotoSansKR-Regular.otf"


def sfnt(tables: dict[bytes, bytes], *, at: int = 0) -> bytes:
    """표만 있는 글꼴. `at` 은 이 글꼴이 모음 안에서 시작하는 자리다."""
    head, body, where = b"", b"", at + 12 + 16 * len(tables)
    for tag, data in tables.items():
        head += struct.pack(">4sIII", tag, 7, where, len(data))
        body += data + bytes(-len(data) % 4)
        where += len(data) + (-len(data) % 4)
    return struct.pack(">4sHHHH", b"\0\1\0\0", len(tables), 0, 0, 0) + head + body


def tables_of(font: bytes) -> dict[bytes, bytes]:
    rows = [struct.unpack_from(">4sIII", font, 12 + 16 * i) for i in range(struct.unpack_from(">H", font, 4)[0])]
    return {tag: font[where:where + size] for tag, _, where, size in rows}


@pytest.fixture
def fonts(tmp_path, monkeypatch):
    folder = tmp_path / "Fonts"
    folder.mkdir()
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path / "data"))
    monkeypatch.setattr(preview_fonts, "_system_folder", lambda: folder)
    monkeypatch.setattr(preview_fonts, "_failed", {})
    monkeypatch.setattr(preview_fonts, "FACES", {
        NAME: Face(("gone.ttf", "malgun.ttf"), "KR.otf", len(NOTO), hashlib.sha256(NOTO).hexdigest())})
    return folder


@pytest.fixture
def github(monkeypatch):
    """받는 서버. `answers` 를 차례로 내고, 청한 주소를 `asked` 에 적는다."""
    class Server:
        answers: list = []
        asked: list[str] = []

        def __call__(self, request: httpx.Request) -> httpx.Response:
            self.asked.append(str(request.url))
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return httpx.Response(200, content=answer)

    server = Server()
    server.answers, server.asked = [], []
    monkeypatch.setattr(preview_fonts, "_transport", httpx.MockTransport(server))
    return server


@pytest.fixture
def ask():
    app = FastAPI()
    app.include_router(preview_fonts.router, prefix="/api")
    client = TestClient(app, base_url="http://127.0.0.1:8100", client=("127.0.0.1", 50000))
    return lambda name=NAME, **headers: client.get(f"/api/preview-fonts/{name}", headers=headers)


def test_a_direct_local_request_gets_this_computers_font(fonts, github, ask):
    (fonts / "malgun.ttf").write_bytes(sfnt({b"cmap": b"map", b"glyf": b"outlines", b"EBDT": b"bitmaps"}))
    answer = ask()
    assert answer.status_code == 200 and answer.headers["content-type"] == "font/ttf"
    assert tables_of(answer.content) == {b"cmap": b"map", b"glyf": b"outlines"}
    assert github.asked == []


def test_the_first_font_of_a_collection_stands_alone(fonts, github, ask):
    first = sfnt({b"cmap": b"first", b"glyf": b"one"}, at=16)
    second = sfnt({b"cmap": b"second"}, at=16 + len(first))
    (fonts / "malgun.ttf").write_bytes(struct.pack(">4sIII", b"ttcf", 0x10000, 1, 16) + first + second)
    assert tables_of(ask().content) == {b"cmap": b"first", b"glyf": b"one"}


@pytest.mark.parametrize("damaged", [b"", b"not a font at all", sfnt({b"glyf": b"outlines"})[:-4]])
def test_a_damaged_font_counts_as_missing(fonts, github, ask, damaged):
    (fonts / "malgun.ttf").write_bytes(damaged)
    github.answers = [NOTO]
    assert ask().content == NOTO


def test_another_device_gets_the_free_font_downloaded_once(fonts, github, ask):
    (fonts / "malgun.ttf").write_bytes(sfnt({b"glyf": b"outlines"}))
    github.answers = [NOTO]
    for _ in range(2):
        answer = ask(**{"X-Forwarded-For": "100.64.0.7"})
        assert answer.content == NOTO and answer.headers["content-type"] == "font/otf"
    assert github.asked == [preview_fonts.NOTO + "KR.otf"]


def test_a_kept_file_that_changed_is_downloaded_again(fonts, github, ask):
    github.answers = [NOTO, NOTO]
    ask()
    preview_fonts._kept(NAME).write_bytes(b"cut")
    assert ask().content == NOTO and len(github.asked) == 2


@pytest.mark.parametrize("answer", [httpx.ConnectError("offline"), b"another file", NOTO + b"more"])
def test_a_failed_download_is_said_and_not_repeated_at_once(fonts, github, ask, answer, monkeypatch):
    github.answers = [answer, NOTO]
    assert ask().status_code == 503
    assert ask().status_code == 503 and len(github.asked) == 1 and not preview_fonts._kept(NAME).exists()
    monkeypatch.setattr(preview_fonts, "RETRY_AFTER", 0.0)
    assert ask().content == NOTO


def test_only_the_five_faces_are_served(fonts, github, ask):
    assert ask("Carlito-Regular.ttf").status_code == 404


def test_the_pins_belong_to_the_package_the_screens_use():
    """꾸러미의 판을 올리면 `FACES` 의 크기 · 해시 · 커밋을 새 판의 파일과 맞춘 뒤 `PACKAGE` 를 고친다."""
    lock = (REPO / "runtime" / "pnpm-lock.yaml").read_text(encoding="utf-8")
    assert f"'{preview_fonts.PACKAGE}':" in lock
    assert len(preview_fonts.FACES) == 5


def test_font_cache_refuses_paths_outside_its_directory(fonts):
    with pytest.raises(preview_fonts.Unavailable):
        preview_fonts._kept("../not-a-font")
