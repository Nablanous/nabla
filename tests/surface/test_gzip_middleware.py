"""선택적 HTTP GZip 압축 미들웨어 시험."""
from __future__ import annotations

import gzip
import os
import threading
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.testclient import TestClient

from backend import gzip_middleware, static_ui
from backend.gzip_middleware import SelectiveGZipMiddleware, _accepts_gzip
from backend.main import create_app


def _make_mini_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(SelectiveGZipMiddleware, minimum_size=1024, compresslevel=5)

    @app.get("/api/big")
    def big_json():
        return JSONResponse({"items": ["nabla-perf-payload-" + str(i) for i in range(120)]}, headers={"Vary": "Origin"})

    @app.get("/api/small")
    def small_json():
        return JSONResponse({"ok": True})

    @app.get("/api/sse")
    def sse_stream():
        def gen():
            for i in range(40):
                yield f"data: {'x' * 64}-{i}\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.get("/api/bin")
    def binary_blob():
        return Response(content=b"\x89PNG\r\n" + (b"0" * 4096), media_type="image/png")

    @app.get("/api/precompressed")
    def precompressed():
        raw = gzip.compress(b"already-compressed-" * 200)
        return Response(content=raw, media_type="application/json", headers={"Content-Encoding": "gzip"})

    @app.get("/api/runtime/probe")
    def runtime_proxy_passthrough():
        return Response(content=("runtime-upstream-" * 200).encode("utf-8"), media_type="application/json")

    return app


def test_accepts_gzip_header_parsing() -> None:
    assert _accepts_gzip([(b"accept-encoding", b"gzip, deflate, br")]) is True
    assert _accepts_gzip([(b"accept-encoding", b"br, gzip;q=0.5")]) is True
    assert _accepts_gzip([(b"accept-encoding", b"gzip;q=0, br")]) is False
    assert _accepts_gzip([(b"accept-encoding", b"gzip;q=0, *;q=1")]) is False
    assert _accepts_gzip([(b"accept-encoding", b"*;q=1, identity;q=0")]) is True
    assert _accepts_gzip([(b"accept-encoding", b"*")]) is True
    assert _accepts_gzip([(b"accept-encoding", b"*;q=0")]) is False
    assert _accepts_gzip([(b"accept-encoding", b"x-notgzip, br")]) is False
    assert _accepts_gzip([]) is False


def test_selective_gzip_compresses_large_json_and_merges_vary() -> None:
    client = TestClient(_make_mini_app())
    r = client.get("/api/big", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers.get("content-encoding") == "gzip"
    vary = {v.strip().lower() for v in r.headers.get("vary", "").split(",")}
    assert {"origin", "accept-encoding"} <= vary
    assert len(r.json()["items"]) == 120

    r_no_gzip = client.get("/api/big", headers={"Accept-Encoding": "identity"})
    assert r_no_gzip.status_code == 200
    assert "content-encoding" not in r_no_gzip.headers


def test_a_very_large_answer_is_compressed_off_the_event_loop(monkeypatch) -> None:
    """십몇 MB 를 줄이는 동안에도 서버는 다른 요청을 받는다(D851)."""
    app = _make_mini_app()
    loop_thread, seen = [], []

    @app.get("/api/huge")
    async def huge():
        loop_thread.append(threading.get_ident())
        return JSONResponse({"items": ["x" * 64] * (gzip_middleware.ASIDE // 32)})

    compress = gzip.compress

    def watched(body, **kw):
        seen.append((len(body) > gzip_middleware.ASIDE, threading.get_ident()))
        return compress(body, **kw)
    monkeypatch.setattr(gzip_middleware.gzip, "compress", watched)
    with TestClient(app) as client:
        huge = client.get("/api/huge", headers={"Accept-Encoding": "gzip"})
        small = client.get("/api/big", headers={"Accept-Encoding": "gzip"})
    assert huge.headers["content-encoding"] == small.headers["content-encoding"] == "gzip"
    assert len(huge.json()["items"]) == gzip_middleware.ASIDE // 32 and len(small.json()["items"]) == 120
    assert [(large, thread == loop_thread[0]) for large, thread in seen] == [(True, False), (False, True)]


def test_answers_for_this_computers_own_window_are_not_compressed() -> None:
    """망을 건너지 않는 답을 줄이느라 이벤트 루프를 세우지 않는다(D827). 다른 기기로 가는 답 - LAN · tailnet 리스너, 프록시와 터널 - 은 전처럼 줄인다."""
    app = _make_mini_app()

    def ask(address: str = "127.0.0.1", **headers: str) -> Response:
        return TestClient(app, client=(address, 50000)).get("/api/big", headers={"Accept-Encoding": "gzip", **headers})

    here = ask()
    assert "content-encoding" not in here.headers
    assert {value.strip().lower() for value in here.headers["vary"].split(",")} == {"origin", "accept-encoding"}
    for far in (ask("192.168.0.7"), ask("127.0.0.2"), ask(**{"X-Nabla-Ingress": "lan"}), ask(**{"X-Forwarded-For": "100.64.0.9"}),
                ask(**{"Accept-Encoding": "gzip, identity;q=0"})):
        assert far.headers["content-encoding"] == "gzip" and far.json() == here.json()


def test_selective_gzip_skips_small_sse_binary_precompressed_and_runtime_proxy() -> None:
    client = TestClient(_make_mini_app())
    headers = {"Accept-Encoding": "gzip"}

    small = client.get("/api/small", headers=headers)
    assert small.status_code == 200
    assert "content-encoding" not in small.headers

    sse = client.get("/api/sse", headers=headers)
    assert sse.status_code == 200
    assert "content-encoding" not in sse.headers
    assert sse.headers["content-type"].startswith("text/event-stream")
    assert "data: " in sse.text

    binary = client.get("/api/bin", headers=headers)
    assert binary.status_code == 200
    assert "content-encoding" not in binary.headers

    pre = client.get("/api/precompressed", headers=headers)
    assert pre.status_code == 200
    assert pre.headers.get("content-encoding") == "gzip"
    assert pre.text.startswith("already-compressed-")

    runtime = client.get("/api/runtime/probe", headers=headers)
    assert runtime.status_code == 200
    assert "content-encoding" not in runtime.headers
    assert runtime.text.startswith("runtime-upstream-")


def test_built_static_js_asset_is_gzip_compressed_and_preserves_cache_control(tmp_path: Path, monkeypatch) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>nabla</title>", encoding="utf-8")
    # 64 KiB 를 넘는 파일은 조각을 여럿으로 나눠 보낸다.
    payload = "export const chunk = " + repr("nabla-bundle-" * 6000) + ";\n"
    (dist / "assets" / "index-big.js").write_text(payload, encoding="utf-8", newline="\n")
    monkeypatch.setenv(static_ui.DIST_ENV, str(dist))
    client = TestClient(create_app())

    r = client.get("/assets/index-big.js", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers.get("content-encoding") == "gzip"
    assert r.headers.get("cache-control") == static_ui.ASSETS_CACHE
    assert r.headers["content-type"].startswith("text/javascript")
    assert "accept-encoding" in r.headers.get("vary", "").lower()
    gzip_etag = r.headers.get("etag", "")
    assert gzip_etag.startswith('W/"') and gzip_etag.endswith('-gzip"')
    assert r.text == payload

    # Identity representation gets distinct ETag and Vary: Accept-Encoding
    r_id = client.get("/assets/index-big.js", headers={"Accept-Encoding": "identity"})
    assert r_id.status_code == 200
    assert "content-encoding" not in r_id.headers
    assert "accept-encoding" in r_id.headers.get("vary", "").lower()
    id_etag = r_id.headers.get("etag", "")
    assert id_etag and id_etag != gzip_etag

    # Conditional 304 preserves matching ETag, Cache-Control, and Vary: Accept-Encoding for both encodings (RFC 9110 §15.4.5)
    r_304_gz = client.get("/assets/index-big.js", headers={"Accept-Encoding": "gzip", "If-None-Match": gzip_etag})
    assert r_304_gz.status_code == 304
    assert r_304_gz.headers.get("etag") == gzip_etag
    assert r_304_gz.headers.get("cache-control") == static_ui.ASSETS_CACHE
    assert "accept-encoding" in r_304_gz.headers.get("vary", "").lower()

    # Identity ETag on a gzip-accepting request MUST NOT match the gzip representation (RFC 9110 §13.1.2)
    r_mismatch = client.get("/assets/index-big.js", headers={"Accept-Encoding": "gzip", "If-None-Match": id_etag})
    assert r_mismatch.status_code == 200
    assert r_mismatch.headers.get("content-encoding") == "gzip"
    assert r_mismatch.headers.get("etag") == gzip_etag
    assert r_mismatch.text == payload

    # If-Modified-Since only on a gzip-accepting request returns 304 with the gzip ETag (RFC 9110 §15.4.5)
    last_mod = r.headers["last-modified"]
    r_ims_gz = client.get("/assets/index-big.js", headers={"Accept-Encoding": "gzip", "If-Modified-Since": last_mod})
    assert r_ims_gz.status_code == 304
    assert r_ims_gz.headers.get("etag") == gzip_etag
    assert "accept-encoding" in r_ims_gz.headers.get("vary", "").lower()

    # If-None-Match takes precedence over If-Modified-Since (RFC 9110 §13.1.3)
    r_both = client.get(
        "/assets/index-big.js",
        headers={"Accept-Encoding": "gzip", "If-None-Match": id_etag, "If-Modified-Since": last_mod},
    )
    assert r_both.status_code == 200
    assert r_both.headers.get("etag") == gzip_etag

    # Small (< minimum_size) file stays identity even when gzip is accepted, so identity ETag & IMS match identity ETag
    (dist / "assets" / "tiny.js").write_text("export const x = 1;\n", encoding="utf-8", newline="\n")
    r_tiny = client.get("/assets/tiny.js", headers={"Accept-Encoding": "gzip"})
    assert r_tiny.status_code == 200
    assert "content-encoding" not in r_tiny.headers
    tiny_etag = r_tiny.headers["etag"]
    assert not tiny_etag.endswith('-gzip"')
    r_tiny_ims = client.get(
        "/assets/tiny.js",
        headers={"Accept-Encoding": "gzip", "If-Modified-Since": r_tiny.headers["last-modified"]},
    )
    assert r_tiny_ims.status_code == 304
    assert r_tiny_ims.headers.get("etag") == tiny_etag
    tiny_tag = tiny_etag.removeprefix("W/")[1:-1]
    r_tiny_wrong_gz = client.get(
        "/assets/tiny.js",
        headers={"Accept-Encoding": "gzip", "If-None-Match": f'W/"{tiny_tag}-gzip"'},
    )
    assert r_tiny_wrong_gz.status_code == 200
    assert r_tiny_wrong_gz.headers.get("etag") == tiny_etag

    r_304_id = client.get("/assets/index-big.js", headers={"Accept-Encoding": "identity", "If-None-Match": id_etag})
    assert r_304_id.status_code == 304
    assert r_304_id.headers.get("etag") == id_etag
    assert "accept-encoding" in r_304_id.headers.get("vary", "").lower()

    # 설치본 정적 파일은 identity 표현에서도 범위 요청에 전체 파일을 보낸다.
    r_range_id = client.get("/assets/index-big.js", headers={"Accept-Encoding": "identity", "Range": "bytes=0-2047"})
    assert r_range_id.status_code == 200
    assert "content-encoding" not in r_range_id.headers
    assert "accept-encoding" in r_range_id.headers.get("vary", "").lower()
    assert r_range_id.headers.get("cache-control") == static_ui.ASSETS_CACHE
    assert r_range_id.headers["accept-ranges"] == "none"
    assert "content-range" not in r_range_id.headers
    assert r_range_id.text == payload

    # Gzip-selected response ignores Range (RFC 9110 §14.2), omits Accept-Ranges, and respects identity;q=0 (RFC 9110 §12.5.3)
    for ae in ("gzip;q=1, identity;q=0", "*;q=1, identity;q=0"):
        r_range_gz = client.get(
            "/assets/index-big.js",
            headers={"Accept-Encoding": ae, "Range": "bytes=0-15"},
        )
        assert r_range_gz.status_code == 200, ae
        assert r_range_gz.headers.get("content-encoding") == "gzip"
        assert r_range_gz.headers.get("etag") == gzip_etag
        assert "accept-ranges" not in r_range_gz.headers
        assert r_range_gz.text == payload

    # HEAD matches gzip GET metadata (ETag, Content-Encoding, Vary, no uncompressed Content-Length/Accept-Ranges) and conditional 304
    r_head = client.head("/assets/index-big.js", headers={"Accept-Encoding": "gzip"})
    assert r_head.status_code == 200
    assert r_head.headers.get("content-encoding") == "gzip"
    assert r_head.headers.get("etag") == gzip_etag
    assert "accept-encoding" in r_head.headers.get("vary", "").lower()
    assert "content-length" not in r_head.headers
    assert "accept-ranges" not in r_head.headers

    r_head_304 = client.head("/assets/index-big.js", headers={"Accept-Encoding": "gzip", "If-None-Match": gzip_etag})
    assert r_head_304.status_code == 304
    assert r_head_304.headers.get("etag") == gzip_etag
    assert r_head_304.headers.get("cache-control") == static_ui.ASSETS_CACHE
    assert "accept-encoding" in r_head_304.headers.get("vary", "").lower()

    # HEAD MUST ignore Range per RFC 9110 §14.2 (both unsatisfiable and valid ranges still evaluate to 304)
    r_head_rng_ims = client.head(
        "/assets/index-big.js",
        headers={"Accept-Encoding": "gzip", "Range": "bytes=9999999-", "If-Modified-Since": last_mod},
    )
    assert r_head_rng_ims.status_code == 304
    assert r_head_rng_ims.headers.get("etag") == gzip_etag

    r_head_rng_inm = client.head(
        "/assets/index-big.js",
        headers={"Accept-Encoding": "gzip", "Range": "bytes=0-15", "If-None-Match": gzip_etag},
    )
    assert r_head_rng_inm.status_code == 304
    assert r_head_rng_inm.headers.get("etag") == gzip_etag

    # Range does NOT change selected gzip representation during conditional revalidation (all return 304 with gzip_etag)
    for rng in ("bytes=0-15", "bytes=9999999-", "bytes=x-y"):
        r_rng_304 = client.get(
            "/assets/index-big.js",
            headers={"Accept-Encoding": "gzip", "Range": rng, "If-None-Match": gzip_etag},
        )
        assert r_rng_304.status_code == 304, rng
        assert r_rng_304.headers.get("etag") == gzip_etag
        assert r_rng_304.headers.get("cache-control") == static_ui.ASSETS_CACHE
        assert "accept-encoding" in r_rng_304.headers.get("vary", "").lower()

    # Wrong weekday in If-Modified-Since MUST be ignored (2030-12-31 is Tuesday, not Monday)
    r_bad_weekday = client.get(
        "/assets/index-big.js",
        headers={"Accept-Encoding": "gzip", "If-Modified-Since": "Mon, 31 Dec 2030 00:00:00 GMT"},
    )
    assert r_bad_weekday.status_code == 200
    assert r_bad_weekday.headers.get("content-encoding") == "gzip"

    # Stale If-Range + Range still evaluates If-None-Match / If-Modified-Since against gzip ETag (RFC 9110 §13.2.2)
    r_ir_gz = client.get(
        "/assets/index-big.js",
        headers={"Accept-Encoding": "gzip", "Range": "bytes=0-15", "If-Range": '"stale"', "If-None-Match": gzip_etag},
    )
    assert r_ir_gz.status_code == 304
    assert r_ir_gz.headers.get("etag") == gzip_etag

    r_ir_id = client.get(
        "/assets/index-big.js",
        headers={"Accept-Encoding": "gzip", "Range": "bytes=0-15", "If-Range": '"stale"', "If-None-Match": id_etag},
    )
    assert r_ir_id.status_code == 200
    assert r_ir_id.headers.get("content-encoding") == "gzip"
    assert r_ir_id.headers.get("etag") == gzip_etag

    r_ir_ims = client.get(
        "/assets/index-big.js",
        headers={"Accept-Encoding": "gzip", "Range": "bytes=0-15", "If-Range": '"stale"', "If-Modified-Since": last_mod},
    )
    assert r_ir_ims.status_code == 304
    assert r_ir_ims.headers.get("etag") == gzip_etag

    # Invalid calendar date or duplicate If-Modified-Since headers MUST be ignored (RFC 9110 §13.1.3)
    r_bad_date = client.get(
        "/assets/index-big.js",
        headers={"Accept-Encoding": "gzip", "If-Modified-Since": "Thu, 32 Dec 2026 00:00:00 GMT"},
    )
    assert r_bad_date.status_code == 200
    assert r_bad_date.headers.get("content-encoding") == "gzip"

    r_dup_ims = client.get(
        "/assets/index-big.js",
        headers=[
            ("Accept-Encoding", "gzip"),
            ("If-Modified-Since", last_mod),
            ("If-Modified-Since", "Thu, 01 Jan 1970 00:00:00 GMT"),
        ],
    )
    assert r_dup_ims.status_code == 200
    assert r_dup_ims.headers.get("content-encoding") == "gzip"

    # Wildcard If-None-Match: * matches any existing 200 representation consistently for both gzip and identity (RFC 9110 §13.1.2)
    for ae in ("gzip", "identity"):
        r_health_star = client.get("/health", headers={"Accept-Encoding": ae, "If-None-Match": "*"})
        assert r_health_star.status_code == 304
        r_js_star = client.get("/assets/index-big.js", headers={"Accept-Encoding": ae, "If-None-Match": "*"})
        assert r_js_star.status_code == 304
        r_js_star_head = client.head("/assets/index-big.js", headers={"Accept-Encoding": ae, "If-None-Match": "*"})
        assert r_js_star_head.status_code == 304

    # JS, HTML, PNG 의 304 는 파일 핸들에서 본문을 읽지 않는다.
    (dist / "assets" / "pic.png").write_bytes(b"\x89PNG\r\n" + (b"0" * 4096))
    r_html = client.get("/index.html", headers={"Accept-Encoding": "gzip"})
    r_png = client.get("/assets/pic.png", headers={"Accept-Encoding": "gzip"})
    read_sizes: list[int] = []
    real_read = os.read

    def tracking_read(fd, size):
        read_sizes.append(size)
        return real_read(fd, size)

    monkeypatch.setattr(os, "read", tracking_read)
    assert client.get(
        "/assets/index-big.js",
        headers={"Accept-Encoding": "gzip", "If-Modified-Since": last_mod},
    ).status_code == 304
    r_html_304 = client.get(
        "/index.html",
        headers={"Accept-Encoding": "gzip", "If-Modified-Since": r_html.headers["last-modified"]},
    )
    assert r_html_304.status_code == 304
    assert r_html_304.headers.get("cache-control") == static_ui.PAGE_CACHE
    r_png_304 = client.get(
        "/assets/pic.png",
        headers={"Accept-Encoding": "gzip", "If-Modified-Since": r_png.headers["last-modified"]},
    )
    assert r_png_304.status_code == 304
    assert r_png_304.headers.get("etag") == r_png.headers["etag"]
    assert read_sizes == []

    # gzip 대상이 아닌 바이너리 정적 파일도 범위 요청에 전체를 보낸다.
    r_png_range = client.get("/assets/pic.png", headers={"Accept-Encoding": "gzip", "Range": "bytes=0-63"})
    assert r_png_range.status_code == 200
    assert "content-encoding" not in r_png_range.headers
    assert r_png_range.headers["accept-ranges"] == "none"
    assert r_png_range.content == r_png.content

    # identity 의 q 값이 높으면 압축하지 않은 전체 파일을 보낸다(RFC 9110 §12.5.3).
    r_id_pref = client.get(
        "/assets/index-big.js",
        headers={"Accept-Encoding": "gzip;q=0.1, identity;q=1", "Range": "bytes=0-15"},
    )
    assert r_id_pref.status_code == 200
    assert "content-encoding" not in r_id_pref.headers
    assert r_id_pref.text == payload
    assert "accept-encoding" in r_id_pref.headers.get("vary", "").lower()

    r_star_pref = client.get(
        "/assets/index-big.js",
        headers={"Accept-Encoding": "gzip;q=0.5, *;q=1", "Range": "bytes=0-15"},
    )
    assert r_star_pref.status_code == 200
    assert "content-encoding" not in r_star_pref.headers
    assert r_star_pref.text == payload

    # Explicit identity exclusion (identity;q=0 or *;q=0) compresses even below minimum_size and keeps GET/HEAD ETag consistent
    (dist / "assets" / "tiny.js").write_text("console.log('tiny');", encoding="utf-8")
    r_tiny_no_id = client.get("/assets/tiny.js", headers={"Accept-Encoding": "gzip, identity;q=0"})
    assert r_tiny_no_id.status_code == 200
    assert r_tiny_no_id.headers.get("content-encoding") == "gzip"
    assert r_tiny_no_id.text == "console.log('tiny');"
    r_tiny_head = client.head("/assets/tiny.js", headers={"Accept-Encoding": "gzip, identity;q=0"})
    assert r_tiny_head.status_code == 200
    assert r_tiny_head.headers.get("content-encoding") == "gzip"
    assert r_tiny_head.headers.get("etag") == r_tiny_no_id.headers.get("etag")
    r_tiny_304 = client.get(
        "/assets/tiny.js",
        headers={"Accept-Encoding": "gzip, identity;q=0", "If-None-Match": r_tiny_no_id.headers["etag"]},
    )
    assert r_tiny_304.status_code == 304
    r_tiny_star0 = client.get("/assets/tiny.js", headers={"Accept-Encoding": "gzip;q=0.5, *;q=0"})
    assert r_tiny_star0.status_code == 200
    assert r_tiny_star0.headers.get("content-encoding") == "gzip"

    # x-gzip alias is treated identically to gzip (RFC 9110 §8.4.1.3)
    r_tiny_xgzip = client.get("/assets/tiny.js", headers={"Accept-Encoding": "x-gzip, identity;q=0"})
    assert r_tiny_xgzip.status_code == 200
    assert r_tiny_xgzip.headers.get("content-encoding") == "gzip"
    assert r_tiny_xgzip.text == "console.log('tiny');"

    # HEAD ignores Range regardless of selected encoding (RFC 9110 §14.2)
    for bad_range in ("bytes=0-15", "bytes=999999-1000000"):
        r_head_id_range = client.head(
            "/assets/index-big.js",
            headers={"Accept-Encoding": "gzip;q=0.1, identity;q=1", "Range": bad_range},
        )
        assert r_head_id_range.status_code == 200
        assert "content-encoding" not in r_head_id_range.headers

    # Duplicate or invalid-weekday If-Modified-Since is ignored on identity-selected GET and HEAD too (RFC 9110 §13.1.3)
    for method in ("GET", "HEAD"):
        r_dup_id = client.request(
            method,
            "/assets/index-big.js",
            headers=[
                ("Accept-Encoding", "gzip;q=0.1, identity;q=1"),
                ("If-Modified-Since", last_mod),
                ("If-Modified-Since", "Thu, 01 Jan 1970 00:00:00 GMT"),
            ],
        )
        assert r_dup_id.status_code == 200
        assert "content-encoding" not in r_dup_id.headers
        r_bad_wd_id = client.request(
            method,
            "/assets/index-big.js",
            headers={
                "Accept-Encoding": "gzip;q=0.1, identity;q=1",
                "If-Modified-Since": "Mon, 31 Dec 2030 00:00:00 GMT",
            },
        )
        assert r_bad_wd_id.status_code == 200


def test_pathsend_event_flushes_buffered_response_start() -> None:
    import asyncio

    sent: list[dict] = []

    async def mock_app(scope, receive, send):
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"text/javascript"), (b"content-length", b"4096")],
        })
        await send({"type": "http.response.pathsend", "path": "/tmp/fake.js"})

    async def run():
        mw = SelectiveGZipMiddleware(mock_app, minimum_size=1024)
        scope = {"type": "http", "method": "GET", "path": "/assets/a.js", "headers": [(b"accept-encoding", b"gzip")]}
        await mw(scope, lambda: None, lambda msg: _append(sent, msg))

    async def _append(dst, msg):
        dst.append(msg)

    asyncio.run(run())
    assert [m["type"] for m in sent] == ["http.response.start", "http.response.pathsend"]
