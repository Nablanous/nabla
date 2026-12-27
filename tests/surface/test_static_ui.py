"""설치본의 화면 서빙(D145) — `NABLA_UI_DIST` 가 있을 때만 빌드된 화면을 같은 출처로 내주고, API 의 응답 모양은 그대로다.

화면은 FastAPI 의 낮은 우선순위 라우트(`app.frontend()`)로 붙는다. 일반 라우트가 먼저 맞으므로 없는 API 경로는 JSON 404,
메서드가 틀린 요청은 405 로 남아야 한다 — 화면 fallback 이 API 의 실패를 200 짜리 HTML 로 바꾸면 클라이언트가 조용히 깨진다.
"""
from __future__ import annotations

import json
import mimetypes
import os
import subprocess

import pytest
from starlette.testclient import TestClient

from _paths import REPO_ROOT
from backend import static_ui
from backend.main import create_app


@pytest.fixture
def dist(tmp_path):
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><title>nabla-ui-marker</title>", encoding="utf-8")
    (root / "assets" / "index-abc123.js").write_bytes(b"export const x = 1\n")
    (root / "assets" / "index-abc123.css").write_text("body{}\n", encoding="utf-8")
    (root / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    return root


@pytest.fixture
def served(dist, monkeypatch):
    monkeypatch.setenv(static_ui.DIST_ENV, str(dist))
    return TestClient(create_app())


def test_nothing_is_served_without_the_dist_env(monkeypatch):
    monkeypatch.delenv(static_ui.DIST_ENV, raising=False)
    r = TestClient(create_app()).get("/", headers={"Accept": "text/html"})
    assert r.status_code == 404


def test_index_is_served_with_no_cache(served):
    r = served.get("/", headers={"Accept": "text/html"})
    assert r.status_code == 200
    assert "nabla-ui-marker" in r.text
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["cache-control"] == static_ui.PAGE_CACHE


def test_the_page_opens_inside_no_other_page(served):
    """이 PC 의 다른 포트에서 연 페이지는 앱과 같은 사이트라 요청 검사를 지나고, 그 틀 안의 앱은 스스로 로그인한다. 틀에 넣는 것 자체를 브라우저가 거절하게 한다."""
    for path in ("/", "/index.html"):
        r = served.get(path, headers={"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "iframe"})
        assert r.status_code == 200
        assert (r.headers.get("content-security-policy"), r.headers.get("x-frame-options")) == ("frame-ancestors 'none'", "DENY")


def test_assets_get_a_fixed_mime_and_long_cache(dist, monkeypatch):
    # Windows 레지스트리가 `.js` 를 text/plain 으로 주는 기계를 흉내 낸다 — attach 가 덮어야 한다.
    mimetypes.add_type("text/plain", ".js")
    monkeypatch.setenv(static_ui.DIST_ENV, str(dist))
    client = TestClient(create_app())
    js = client.get("/assets/index-abc123.js")
    assert js.status_code == 200
    assert js.headers["content-type"].startswith("text/javascript")
    assert js.headers["cache-control"] == static_ui.ASSETS_CACHE
    css = client.get("/assets/index-abc123.css")
    assert css.headers["content-type"].startswith("text/css")


def test_unknown_api_paths_stay_json_404(served):
    r = served.get("/api/no-such-route", headers={"Accept": "text/html"})
    assert r.status_code == 404
    assert r.json() == {"detail": "Not Found"}
    missing = served.get("/no-such-file.js", headers={"Accept": "text/html"})
    assert missing.status_code == 404


def test_api_and_health_responses_get_no_cache_header(served):
    """캐시 헤더는 화면 파일의 200 에만 — API 와 `/health` 의 200 은 건드리지 않는다(앞으로 API 가 자기 Cache-Control 을 써도
    덮이지 않게)."""
    health = served.get("/health")
    assert health.status_code == 200 and "cache-control" not in health.headers
    api = served.get("/api/terminals")
    assert api.status_code == 200 and "cache-control" not in api.headers


def _walk(routes, prefix: str = ""):
    """`app.routes` 평탄화 — 이 FastAPI 는 include 한 라우터를 객체 하나(`_IncludedRouter`)로 넣는다(골든 테스트와 같은 규칙)."""
    for r in routes:
        inner = getattr(r, "original_router", None) or getattr(r, "router", None)
        sub = getattr(inner, "routes", None) if inner is not None else getattr(r, "routes", None)
        if sub:
            ctx = getattr(r, "include_context", None)
            yield from _walk(sub, prefix + (getattr(ctx, "prefix", "") or ""))
            continue
        path = getattr(r, "path", None)
        if path:
            yield prefix + path, frozenset(getattr(r, "methods", None) or {"WS"})


def test_get_on_a_post_only_route_stays_405(served):
    # 알파벳 첫 경로는 동적 GET 경로가 가릴 수 있다(approvals/{id}의 keys처럼).
    # 메서드가 틀린 고정 경로의 405를 검사할 대상으로 로그인 경로를 명시한다.
    path = "/api/auth/login"
    assert (path, frozenset({"POST"})) in list(_walk(served.app.routes))
    r = served.get(path, headers={"Accept": "text/html"})
    assert r.status_code == 405


def test_the_frontend_does_not_join_app_routes(dist, monkeypatch):
    """라우트 순서 골든은 `app.routes` 를 훑는다 — 화면을 붙여도 그 목록이 같아야 골든이 그대로다."""
    monkeypatch.delenv(static_ui.DIST_ENV, raising=False)
    plain = list(_walk(create_app().routes))
    monkeypatch.setenv(static_ui.DIST_ENV, str(dist))
    with_ui = list(_walk(create_app().routes))
    assert len(plain) > 50 and plain == with_ui


def test_a_dist_without_index_refuses_to_start(tmp_path, monkeypatch):
    (tmp_path / "empty").mkdir()
    monkeypatch.setenv(static_ui.DIST_ENV, str(tmp_path / "empty"))
    with pytest.raises(RuntimeError, match="index.html"):
        create_app()


# ── 미리 압축한 화면 파일(D685 M3) ─────────────────────────────────────────────
# 설치본의 화면 묶음은 압축이 되는 큰 파일을 `<파일>.br` 로만 싣고 곁에 크기 표를 쓴다(desktop/scripts/lib.mjs 의 precompressBundle).

SCRIPT = ("export const value = 1;\n" * 400).encode("utf-8")
FONT = b"OTTO" + bytes(range(256)) * 16


def _write_meta(dist, rels):
    """lib.mjs 처럼 크기 표를 쓴다 - [.br 바이트, 푼 바이트]."""
    import brotli

    files = {}
    for rel in rels:
        stored = (dist / f"{rel}.br").read_bytes()
        files[rel] = [len(stored), len(brotli.decompress(stored))]
    (dist / static_ui.PRECOMPRESS_META).write_text(json.dumps({"schema": 1, "files": files}), encoding="utf-8")


@pytest.fixture
def packed(dist, tmp_path):
    import brotli

    (dist / "assets" / "app-0123abcd.js.br").write_bytes(brotli.compress(SCRIPT, quality=11))
    (dist / "assets" / "font-0123abcd.otf.br").write_bytes(brotli.compress(FONT, quality=11))
    (dist / "assets" / "plain-0123abcd.js.br").write_bytes(brotli.compress(SCRIPT, quality=5))
    (dist / "assets" / "broken-0123abcd.js.br").write_bytes(b"not brotli")
    (dist / "assets" / "both-0123abcd.js").write_bytes(b"export const raw = 1;\n" * 100)
    (dist / "assets" / "both-0123abcd.js.br").write_bytes(brotli.compress(b"export const compressed = 1;\n" * 100))
    (dist / "assets" / "face-0123abcd.ttf").write_bytes(b"\x00\x01\x00\x00" + bytes(64))
    _write_meta(dist, ["assets/app-0123abcd.js", "assets/font-0123abcd.otf"])  # plain 은 표에 없다
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.js.br").write_bytes(brotli.compress(b"export const secret = 1;\n"))
    return dist, outside


@pytest.fixture
def packed_client(packed, monkeypatch):
    dist, _ = packed
    monkeypatch.setenv(static_ui.DIST_ENV, str(dist))
    return TestClient(create_app())


@pytest.fixture
def no_decoding(monkeypatch):
    """`.br` 을 풀면 실패하는 판 - HEAD · 304 가 풀지 않는 것을 잰다."""
    def refuse():
        raise AssertionError("a .br file was decoded")
    monkeypatch.setattr(static_ui, "_decompressor", refuse)


def test_a_br_client_gets_the_stored_bytes_labelled_br(packed_client, packed):
    dist, _ = packed
    r = packed_client.get("/assets/app-0123abcd.js", headers={"Accept-Encoding": "gzip, deflate, br, zstd"})
    assert r.status_code == 200
    assert r.headers["content-encoding"] == "br"
    assert r.headers["content-type"].startswith("text/javascript")
    assert r.headers["cache-control"] == static_ui.ASSETS_CACHE
    assert "accept-encoding" in r.headers["vary"].lower()
    assert r.headers["accept-ranges"] == "none"
    assert r.headers["etag"].startswith('W/"') and r.headers["etag"].endswith('-br"')
    assert int(r.headers["content-length"]) == (dist / "assets" / "app-0123abcd.js.br").stat().st_size
    assert r.content == SCRIPT  # 시험 클라이언트(httpx)가 br 을 푼다


def test_a_client_without_br_gets_the_decoded_bytes_with_the_recorded_length(packed_client):
    plain = packed_client.get("/assets/app-0123abcd.js", headers={"Accept-Encoding": "identity"})
    assert plain.status_code == 200
    assert "content-encoding" not in plain.headers
    assert plain.content == SCRIPT and int(plain.headers["content-length"]) == len(SCRIPT)
    assert plain.headers["etag"].startswith('W/"') and not plain.headers["etag"].endswith('-br"')
    assert plain.headers["cache-control"] == static_ui.ASSETS_CACHE
    # gzip 만 받는 클라이언트도 푼 바이트를 받는다 - 이 층은 압축 층 바깥이라 이벤트 루프에서 다시 gzip 으로 싸지 않는다
    gz = packed_client.get("/assets/app-0123abcd.js", headers={"Accept-Encoding": "gzip"})
    assert gz.status_code == 200 and "content-encoding" not in gz.headers and gz.content == SCRIPT
    font = packed_client.get("/assets/font-0123abcd.otf", headers={"Accept-Encoding": "identity"})
    assert font.status_code == 200 and font.headers["content-type"] == "font/otf" and font.content == FONT


def test_without_a_recorded_size_the_decoded_bytes_flow_with_no_length(packed_client, packed):
    dist, _ = packed
    plain = packed_client.get("/assets/plain-0123abcd.js", headers={"Accept-Encoding": "identity"})
    assert plain.status_code == 200 and plain.content == SCRIPT and "content-length" not in plain.headers
    # 표의 `.br` 크기가 지금 파일과 다르면(다른 굽기의 표) 그 푼 크기를 믿지 않는다
    _write_meta(dist, ["assets/app-0123abcd.js"])
    meta = json.loads((dist / static_ui.PRECOMPRESS_META).read_text(encoding="utf-8"))
    meta["files"]["assets/app-0123abcd.js"][0] += 1
    (dist / static_ui.PRECOMPRESS_META).write_text(json.dumps(meta), encoding="utf-8")
    stale = TestClient(create_app()).get("/assets/app-0123abcd.js", headers={"Accept-Encoding": "identity"})
    assert stale.status_code == 200 and stale.content == SCRIPT and "content-length" not in stale.headers


def test_head_answers_the_same_headers_without_decoding(packed_client, no_decoding):
    br = packed_client.head("/assets/app-0123abcd.js", headers={"Accept-Encoding": "br"})
    assert br.status_code == 200 and br.headers["content-encoding"] == "br" and br.content == b""
    plain = packed_client.head("/assets/app-0123abcd.js", headers={"Accept-Encoding": "identity"})
    assert plain.status_code == 200 and "content-encoding" not in plain.headers and plain.content == b""
    assert int(plain.headers["content-length"]) == len(SCRIPT)
    unknown = packed_client.head("/assets/plain-0123abcd.js", headers={"Accept-Encoding": "identity"})
    assert unknown.status_code == 200 and "content-length" not in unknown.headers


def test_a_revalidation_answers_304_without_decoding(packed_client, no_decoding):
    first = packed_client.head("/assets/app-0123abcd.js", headers={"Accept-Encoding": "identity"})
    for method in (packed_client.get, packed_client.head):
        again = method("/assets/app-0123abcd.js", headers={"Accept-Encoding": "identity", "If-None-Match": first.headers["etag"]})
        assert again.status_code == 304 and again.content == b""
        assert again.headers["cache-control"] == static_ui.ASSETS_CACHE and again.headers["etag"] == first.headers["etag"]
        since = method("/assets/app-0123abcd.js", headers={"Accept-Encoding": "identity", "If-Modified-Since": first.headers["last-modified"]})
        assert since.status_code == 304
    br = packed_client.get("/assets/app-0123abcd.js", headers={"Accept-Encoding": "br"})
    again = packed_client.get("/assets/app-0123abcd.js", headers={"Accept-Encoding": "br", "If-None-Match": br.headers["etag"]})
    assert again.status_code == 304


def test_a_revalidation_names_one_representation(packed_client):
    first = packed_client.get("/assets/app-0123abcd.js", headers={"Accept-Encoding": "br"})
    other = packed_client.get("/assets/app-0123abcd.js", headers={"Accept-Encoding": "identity", "If-None-Match": first.headers["etag"]})
    assert other.status_code == 200 and other.content == SCRIPT


def test_a_range_on_a_stored_br_file_gets_the_whole_file(packed_client):
    r = packed_client.get("/assets/app-0123abcd.js", headers={"Accept-Encoding": "identity", "Range": "bytes=0-9"})
    assert r.status_code == 200 and r.content == SCRIPT and r.headers["accept-ranges"] == "none"
    assert "content-range" not in r.headers


def test_the_original_file_wins_over_its_br_and_fonts_keep_their_type(packed_client):
    r = packed_client.get("/assets/both-0123abcd.js", headers={"Accept-Encoding": "br"})
    assert r.status_code == 200 and r.headers.get("content-encoding") != "br"
    assert r.content.startswith(b"export const raw = 1;")
    ttf = packed_client.get("/assets/face-0123abcd.ttf")
    assert ttf.status_code == 200 and ttf.headers["content-type"] == "font/ttf"


def test_a_damaged_br_file_is_not_handed_out_as_the_asset(packed_client):
    r = packed_client.get("/assets/broken-0123abcd.js", headers={"Accept-Encoding": "identity"})
    assert r.status_code == 500 and r.text == "the precompressed asset is damaged"


def test_the_size_table_is_never_served(packed_client):
    for path in ("/.nabla-br-meta.json", "/.NABLA-BR-META.JSON", "/assets/../.nabla-br-meta.json", "/.nabla-br-meta.json.",
                 "/.nabla-br-meta.json/.", "/assets/..%5c.nabla-br-meta.json"):
        for method in (packed_client.get, packed_client.head):
            r = method(path, headers={"Accept-Encoding": "identity"})
            assert r.status_code in (400, 404), (path, r.status_code)
            assert b"schema" not in r.content, path


def test_hardlinks_to_the_startup_size_table_stay_private(packed_client, packed):
    dist, _ = packed
    meta = dist / static_ui.PRECOMPRESS_META
    for name in ("alias.json", "packed.json.br"):
        os.link(meta, dist / "assets" / name)
    meta.unlink()
    for path in ("/assets/alias.json", "/assets/packed.json"):
        for method in (packed_client.get, packed_client.head):
            for extra in ({}, {"If-None-Match": "*"}, {"Range": "bytes=0-5"}):
                r = method(path, headers={"Accept-Encoding": "br", **extra})
                assert r.status_code == 404
                assert "etag" not in r.headers and b"schema" not in r.content


@pytest.mark.parametrize("initial_table", [False, True], ids=["created", "replaced"])
def test_hardlinks_to_a_new_size_table_are_private(dist, monkeypatch, initial_table):
    meta = dist / static_ui.PRECOMPRESS_META
    if initial_table:
        _write_meta(dist, [])
    monkeypatch.setenv(static_ui.DIST_ENV, str(dist))
    client = TestClient(create_app())
    assert client.get("/assets/index-abc123.js").status_code == 200
    replacement = dist / "new-table"
    replacement.write_text('{"schema": 1, "files": {}}', encoding="utf-8")
    replacement.replace(meta)
    for name in ("alias.json", "packed.json.br"):
        os.link(meta, dist / "assets" / name)
    for path in ("/assets/alias.json", "/assets/packed.json"):
        for method in (client.get, client.head):
            for extra in ({}, {"If-None-Match": "*"}, {"Range": "bytes=0-5"}):
                assert method(path, headers={"Accept-Encoding": "br", **extra}).status_code == 404


@pytest.mark.skipif(os.name != "nt", reason="Windows 8.3 filename")
def test_a_windows_short_name_cannot_serve_the_size_table(packed_client, packed):
    import ctypes
    from ctypes import wintypes
    from pathlib import Path

    dist, _ = packed
    meta = dist / static_ui.PRECOMPRESS_META
    short_path = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
    short_path.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    short_path.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    assert 0 < short_path(str(meta), buffer, len(buffer)) < len(buffer)
    alias = dist / Path(buffer.value).name
    if alias.name.lower() == meta.name.lower():
        pytest.skip("the test volume does not generate 8.3 names")
    with meta.open("rb") as original, alias.open("rb") as short:
        original_info, short_info = os.fstat(original.fileno()), os.fstat(short.fileno())
        assert original_info.st_ino != 0
        assert (original_info.st_dev, original_info.st_ino) == (short_info.st_dev, short_info.st_ino)
    assert packed_client.get(f"/{alias.name}").status_code == 404


def test_plain_assets_serve_the_whole_file_and_keep_validators_without_a_size_table(served):
    path = "/assets/index-abc123.js"
    r = served.get(path, headers={"Accept-Encoding": "identity", "Range": "bytes=0-5"})
    assert r.status_code == 200 and r.content == b"export const x = 1\n"
    assert r.headers["accept-ranges"] == "none"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "content-range" not in r.headers
    head = served.head(path)
    assert head.status_code == 200 and head.content == b""
    for header in ("content-type", "content-length", "last-modified", "etag"):
        assert head.headers[header] == r.headers[header]
    assert int(head.headers["content-length"]) == len(r.content)
    assert served.head(path, headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    assert served.get(path, headers={"If-Modified-Since": r.headers["last-modified"]}).status_code == 304


@pytest.mark.parametrize("disconnect", [False, True], ids=["complete", "disconnected"])
def test_the_plain_response_bounds_reads_and_closes_its_handle(tmp_path, disconnect):
    import asyncio

    asset = tmp_path / "asset.js"
    data = b"x" * (static_ui._CHUNK + 1)
    asset.write_bytes(data)
    fd = os.open(asset, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    response = static_ui._OpenedFileResponse(str(asset), fd, os.fstat(fd))
    chunks = []

    async def send(message):
        if message["type"] == "http.response.body":
            chunks.append(message["body"])
            if disconnect:
                raise BrokenPipeError

    async def receive():
        return {"type": "http.disconnect"}

    scope = {"type": "http", "method": "GET"}
    if disconnect:
        with pytest.raises(BrokenPipeError):
            asyncio.run(response(scope, receive, send))
        assert chunks == [data[:static_ui._CHUNK]]
    else:
        asyncio.run(response(scope, receive, send))
        assert b"".join(chunks) == data and [len(chunk) for chunk in chunks] == [static_ui._CHUNK, 1]
    with pytest.raises(OSError):
        os.fstat(fd)


def test_the_decoded_bytes_stream_in_bounded_chunks(packed):
    """푼 바이트는 한 번에 다 들고 있지 않는다 - 조각마다 보내고, 다 보낸 길이가 표의 길이와 같다."""
    import asyncio

    import brotli

    dist, _ = packed
    big = b"0123456789abcdef" * (64 * 1024)  # 1 MiB, 잘 눌린다
    (dist / "assets" / "big-0123abcd.wasm.br").write_bytes(brotli.compress(big, quality=5))
    _write_meta(dist, ["assets/big-0123abcd.wasm"])
    sent = []

    async def app(scope, receive, send):
        raise AssertionError("the request reached the app behind the layer")

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.disconnect"}

    anchor = static_ui._Root(dist)
    layer = static_ui._Precompressed(app, anchor=anchor)
    scope = {"type": "http", "method": "GET", "path": "/assets/big-0123abcd.wasm", "headers": [(b"accept-encoding", b"identity")]}
    try:
        asyncio.run(layer(scope, receive, send))
    finally:
        anchor.close()
    start, *bodies = sent
    assert start["status"] == 200 and dict(start["headers"])[b"content-length"] == str(len(big)).encode()
    assert dict(start["headers"])[b"content-type"] == b"application/wasm"
    chunks = [m["body"] for m in bodies if m["body"]]
    assert len(chunks) > 4 and max(len(c) for c in chunks) <= 2 * static_ui._CHUNK
    assert b"".join(chunks) == big and bodies[-1]["more_body"] is False


def test_the_response_reads_only_the_handle_it_checked(packed_client, monkeypatch):
    """검사한 핸들에서만 읽는다 - 요청 사이에 경로로 다시 열지 않는다(그 사이 바뀐 파일을 읽지 않게)."""
    import builtins
    from pathlib import Path

    def refuse(*a, **k):
        raise AssertionError("the response opened a file by path")
    assert packed_client.head("/assets/app-0123abcd.js").status_code == 200
    monkeypatch.setattr(builtins, "open", refuse)
    monkeypatch.setattr(Path, "read_bytes", refuse)
    monkeypatch.setattr(Path, "open", refuse)
    assert packed_client.get("/assets/index-abc123.js").content == b"export const x = 1\n"
    for encoding in ("br", "identity"):
        r = packed_client.get("/assets/app-0123abcd.js", headers={"Accept-Encoding": encoding})
        assert r.status_code == 200 and r.content == SCRIPT, encoding


def _folder_link(link, target) -> bool:
    if os.name == "nt":
        return subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True).returncode == 0
    try:
        link.symlink_to(target, target_is_directory=True)
        return True
    except OSError:
        return False


def test_no_br_file_outside_the_built_frontend_is_served(packed_client, packed):
    dist, outside = packed
    for path in ("/assets/%2e%2e/%2e%2e/outside/secret.js", "/assets/..%5c..%5coutside/secret.js", "/../outside/secret.js",
                 "/assets/app-0123abcd.js:x"):
        r = packed_client.get(path, headers={"Accept-Encoding": "identity"})
        assert r.status_code in (400, 404), path
        assert b"secret" not in r.content
    link = dist / "linked"
    if not _folder_link(link, outside):
        pytest.skip("cannot make a folder link here")
    try:
        r = packed_client.get("/linked/secret.js", headers={"Accept-Encoding": "identity"})
        assert r.status_code == 404 and b"secret" not in r.content
    finally:
        os.rmdir(link) if os.name == "nt" else link.unlink()  # 링크만 지운다 - 가리키는 폴더는 그대로


def test_the_stored_file_opens_once_inside_the_folder_and_never_through_a_link(packed):
    dist, outside = packed
    root = static_ui._Root(dist)
    try:
        opened = root.open(["assets", "app-0123abcd.js.br"])
        assert opened is not None
        fd, info = opened
        try:
            assert info.st_size == (dist / "assets" / "app-0123abcd.js.br").stat().st_size
        finally:
            os.close(fd)
        (dist / "assets" / "folder-0123abcd.js.br").mkdir()
        assert root.open(["assets", "folder-0123abcd.js.br"]) is None
        assert root.open(["assets", "missing-0123abcd.js.br"]) is None
        link = dist / "linked"
        if _folder_link(link, outside):
            try:
                assert root.open(["linked", "secret.js.br"]) is None
            finally:
                os.rmdir(link) if os.name == "nt" else link.unlink()
        target = dist / "assets" / "app-0123abcd.js.br"
        file_link = dist / "assets" / "alias-0123abcd.js.br"
        try:
            file_link.symlink_to(target)
        except OSError:
            return  # 파일 링크를 만들 권한이 없는 Windows - 폴더 링크로 위에서 쟀다
        try:
            assert root.open(["assets", "alias-0123abcd.js.br"]) is None
        finally:
            file_link.unlink()
    finally:
        root.close()


def test_the_built_frontend_folder_is_pinned_when_the_layer_starts(packed, tmp_path, monkeypatch):
    """뿌리 폴더는 층이 설 때 쥔다 - 그 뒤 그 자리에 다른 폴더를 바꿔 넣어도 처음의 폴더만 낸다(Windows 는 쥔 동안 옮기지도 못한다)."""
    import brotli

    dist, _ = packed
    monkeypatch.setenv(static_ui.DIST_ENV, str(dist))
    client = TestClient(create_app())
    assert client.head("/assets/app-0123abcd.js").status_code == 200
    moved = tmp_path / "moved-dist"
    if os.name == "nt":
        with pytest.raises(PermissionError):
            dist.rename(moved)
    else:
        dist.rename(moved)
        (dist / "assets").mkdir(parents=True)
        (dist / "assets" / "app-0123abcd.js.br").write_bytes(brotli.compress(b"export const swapped = 1;\n" * 50))
    r = client.get("/assets/app-0123abcd.js", headers={"Accept-Encoding": "identity"})
    assert r.status_code == 200 and r.content == SCRIPT


def test_serving_br_needs_the_bounded_brotli_decoder(monkeypatch):
    """`output_buffer_limit` · `can_accept_more_data` 는 brotli 1.2 부터다 - 그 전 판이면 흐리게 깨지지 않고 까닭을 말한다. 의존성의 바닥도 1.2 다."""
    import sys
    import types

    import brotli

    assert hasattr(brotli.Decompressor(), "can_accept_more_data"), f"the installed brotli {brotli.__version__} predates 1.2"
    old = types.SimpleNamespace(__version__="1.1.0", Decompressor=lambda: types.SimpleNamespace(process=None, is_finished=None))
    monkeypatch.setitem(sys.modules, "brotli", old)
    with pytest.raises(RuntimeError, match="needs brotli 1.2 or newer"):
        static_ui._decompressor()
    floors = {
        "pyproject.toml": (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"),
        "backend/requirements.txt": (REPO_ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8"),
        "uv.lock": (REPO_ROOT / "uv.lock").read_text(encoding="utf-8"),
    }
    assert '"brotli>=1.2,<2"' in floors["pyproject.toml"]
    assert "brotli>=1.2,<2" in floors["backend/requirements.txt"].splitlines()
    assert '{ name = "brotli", specifier = ">=1.2,<2" }' in floors["uv.lock"]


def test_api_paths_never_reach_the_br_files(packed, monkeypatch):
    import brotli

    dist, _ = packed
    (dist / "api").mkdir()
    (dist / "api" / "terminals.br").write_bytes(brotli.compress(b'{"planted": true}'))
    monkeypatch.setenv(static_ui.DIST_ENV, str(dist))
    r = TestClient(create_app()).get("/api/terminals", headers={"Accept-Encoding": "identity"})
    assert r.status_code == 200 and "planted" not in r.text


def test_the_br_layer_sits_outside_compression_and_inside_the_guards(dist, monkeypatch):
    from fastapi.middleware.cors import CORSMiddleware

    from backend import api_auth, http_guard
    from backend.gzip_middleware import SelectiveGZipMiddleware

    monkeypatch.setenv(static_ui.DIST_ENV, str(dist))
    stack = [m.cls for m in create_app().user_middleware]  # 앞이 바깥이다
    order = [http_guard.BrowserGuard, api_auth.ApiAuth, CORSMiddleware, static_ui._Precompressed, SelectiveGZipMiddleware,
             static_ui._CacheHeaders]
    assert [cls for cls in stack if cls in order] == order


def test_the_size_table_has_one_name_in_the_shell_the_backend_and_nablad():
    lib = (REPO_ROOT / "desktop" / "scripts" / "lib.mjs").read_text(encoding="utf-8")
    assert f"export const PRECOMPRESS_META = '{static_ui.PRECOMPRESS_META}'" in lib
    daemon = (REPO_ROOT / "rust" / "nabla-core" / "crates" / "nablad" / "src" / "static_files.rs").read_text(encoding="utf-8")
    assert f'pub const PRECOMPRESS_META: &str = "{static_ui.PRECOMPRESS_META}";' in daemon


def test_pin_folder_closes_handle_if_final_path_lookup_fails(packed, tmp_path, monkeypatch):
    """`_pin_folder` 가 핸들을 연 뒤 경로 조회에서 실패하면 핸들을 반드시 닫아 폴더 잠금을 남기지 않는다."""
    if os.name != "nt":
        pytest.skip("Windows folder-pin handle check")
    dist, _ = packed
    real_k32 = static_ui._kernel32()
    closed = []

    class _SpyKernel32:
        def CreateFileW(self, *args):
            return real_k32.CreateFileW(*args)

        def CloseHandle(self, handle):
            closed.append(handle)
            return real_k32.CloseHandle(handle)

    monkeypatch.setattr(static_ui, "_kernel32", lambda: _SpyKernel32())
    monkeypatch.setattr(static_ui, "_final_path", lambda _handle: (_ for _ in ()).throw(OSError("lookup failed")))
    with pytest.raises(OSError, match="lookup failed"):
        static_ui._pin_folder(str(dist))
    assert len(closed) == 1
    moved = tmp_path / "renamed-after-pin-failure"
    dist.rename(moved)
    assert moved.is_dir()


def test_accept_encoding_reads_q_values_and_the_wildcard():
    def ae(value):
        return static_ui.accepts_brotli([(b"accept-encoding", value.encode("latin-1"))])
    assert ae("gzip, deflate, br")
    assert not ae("gzip, br;q=0")
    assert ae("*") and not ae("*;q=0")
    assert ae("br;q=0.5, *;q=0")
    assert not ae("gzip") and not static_ui.accepts_brotli([])


def test_web_asset_types_come_from_the_table_without_mimetypes(monkeypatch):
    """화면이 쓰는 형식은 표에서 읽는다 - `mimetypes`(Windows 는 첫 호출에 레지스트리를 훑는다)를 부르지 않는다. 표에 없는 확장자만 묻는다."""
    monkeypatch.setattr(mimetypes, "guess_type", lambda *a, **k: pytest.fail("mimetypes was asked"))
    for name, kind in (("assets/app.JS", "text/javascript"), ("index.html", "text/html"), ("a.woff2", "font/woff2"), ("x.wasm", "application/wasm"),
                       ("logo.png", "image/png"), ("favicon.ico", "image/vnd.microsoft.icon"), ("m.js.map", "application/json")):
        assert static_ui._media_type(name) == kind, name
    monkeypatch.setattr(mimetypes, "guess_type", lambda *a, **k: (None, None))
    assert static_ui._media_type("blob.unknown-kind") == "application/octet-stream"
