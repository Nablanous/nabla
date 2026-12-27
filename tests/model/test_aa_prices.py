"""Artificial Analysis 참고 가격(`backend/aa_prices.py`)과 그것이 기대는 AA 미러(`backend/aa_bench.py`)의 하루 한 번 받기.

이 파일이 잠그는 것:
  1. 받기 — AA 를 부르는 것은 미러의 캐시 상태기계뿐이고(하루 한 번 · 캐시가 신선하면 안 부른다 · 실패는 캐시를 지키고 경고 한 줄), 참고 가격은
     캐시만 읽는다(HTTP 0). 키가 없으면 조용히 꺼진다 — 칸도 로그도 오류도 없다.
  2. 키 — 두 이름(`AA_API_KEY` · `ARTIFICIAL_ANALYSIS_API_KEY`) 어느 쪽이든 받고, 값은 HTTP 머리 하나에만 실린다. 로그 · 응답 · 오류 문장에는 없다.
  3. 채우기 — 종량 조합 가운데 공식 단가가 없는 것만 `reference_price`(`source: "artificialanalysis"`)를 받는다. 공식 `price` 와 행의 `pricing`
     (비용 계산 · 비용 문이 읽는 표)은 그대로다. 구독 · 로컬 · 확인 못 한 끝점 · 은퇴 · 가격 표지 · 반쪽 단가 · 손으로 적은 단가표는 손대지 않는다.
  4. 어긋남 — 공식 단가가 있는 종량 조합은 `price_check` 를 받고 문턱(기본 10%, env 로 바꾼다)을 넘으면 `mismatch` 와 경고 한 줄(같은 것은 한 번).
     피크 배수가 있는 끝점은 피크 단가와 맞아도 어긋남이 아니고, 날짜 단계가 있으면 오늘의 단계와 견준다.
  5. 출처 — AA 숫자가 실린 칸마다 출처 주소(artificialanalysis.ai)가 같이 간다.
네트워크 0 — AA 응답은 `httpx.MockTransport` 다(실제 AA 를 부르지 않는다). 모델 이름 · 단가는 지어낸 것이다.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import shutil
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from backend import harness_catalog, aa_bench, aa_prices, availability, model_catalog, storage

from _paths import REPO_ROOT

KEY = "aa-test-key-zzzzzzzzzzzz"            # 가짜 키 — 로그 · 응답에 이 글자가 나오면 실패다
ALIAS_KEY = "aa-alias-key-yyyyyyyyyyyy"
ROTATED_KEY = "aa-rotated-key-wwwwwwwwwwww"
AA_URL = "https://artificialanalysis.ai/"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    for name in aa_bench.KEY_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv(aa_prices.THRESHOLD_ENV, raising=False)
    monkeypatch.setattr(aa_bench, "load_env", lambda: None)          # 실제 .env 의 키가 섞이지 않게 — 시험이 setenv 로만 심는다
    monkeypatch.setattr(aa_bench, "_transport", None)
    monkeypatch.setattr(aa_bench, "_fetch_lock", asyncio.Lock())
    aa_prices.clear_cache()
    yield tmp_path
    aa_prices.clear_cache()


def _aa_row(name, p_in, p_out, *, slug=None, index=50.0):
    return {"name": name, "slug": slug or name.lower().replace(" ", "-").replace(".", "-"),
            "evaluations": {"artificial_analysis_intelligence_index": index},
            "pricing": {"price_1m_input_tokens": p_in, "price_1m_output_tokens": p_out,
                        "price_1m_blended_3_to_1": round((3 * p_in + p_out) / 4, 4)}}


def _payload(*rows):
    return {"data": list(rows) or [_aa_row("Test Model A", 1.0, 4.0), _aa_row("Test Model B", 2.0, 8.0)]}


def _mock(calls, status=200, payload=None, text=None):
    def handle(request):
        calls.append(request)
        if text is not None:
            return httpx.Response(status, text=text)
        return httpx.Response(status, json=payload if payload is not None else _payload())
    return httpx.MockTransport(handle)


def _no_http():
    def handle(request):
        raise AssertionError("the price overlay must not call Artificial Analysis")
    return httpx.MockTransport(handle)


def _write_cache(models, fetched_at="2026-10-28T00:00:00+00:00"):
    p = aa_bench.cache_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"fetched_at": fetched_at, "models": models}), encoding="utf-8")


def _cache_rows(*specs):
    """(이름, 입력, 출력) → 미러가 캐시에 쓰는 정규화 행."""
    return aa_bench._normalize(_payload(*(_aa_row(n, i, o) for n, i, o in specs)))


def _age_cache(hours):
    p = aa_bench.cache_path()
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["fetched_at"] = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    p.write_text(json.dumps(doc), encoding="utf-8")


def _facts(*, metered=True, auth="api_key", unverified=(), combos, harness="h", endpoint="e"):
    return {"harness": harness, "endpoint": endpoint, "metered": metered, "auth_type": auth,
            "endpoint_unverified": list(unverified), "combos": combos}


def _combo(price, status="active"):
    return {"price": price, "status": status, "unverified": []}


def _row(rid, facts, pricing=None):
    return {"id": rid, "interface": "api", "catalog": facts, "pricing": pricing}


def _all_text(records) -> str:
    return "\n".join(r.getMessage() for r in records)


# ── 1. 받기: 하루 한 번 · 캐시 · 실패 · 키 없음 ─────────────────────────────────
async def test_the_background_refresh_fetches_once_a_day_and_serves_the_cache_otherwise(env, monkeypatch):
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    monkeypatch.setenv("AA_API_KEY", KEY)
    first = await aa_bench.refresh_once()
    assert first["status"] == "ok" and first["source"] == "live" and len(calls) == 1
    assert calls[0].headers["x-api-key"] == KEY and str(calls[0].url) == aa_bench.AA_URL
    doc = json.loads(aa_bench.cache_path().read_text(encoding="utf-8"))
    assert doc["fetched_at"] == first["fetched_at"] and doc["models"] == first["models"]       # 디스크 캐시 + 받은 시각
    again = await aa_bench.refresh_once()
    assert again["source"] == "cache" and len(calls) == 1                                       # 24시간 안 — 부르지 않는다
    _age_cache(hours=23)
    assert (await aa_bench.refresh_once())["source"] == "cache" and len(calls) == 1
    _age_cache(hours=25)
    assert (await aa_bench.refresh_once())["source"] == "live" and len(calls) == 2              # 하루가 지나면 한 번


async def test_the_loop_checks_often_but_fetches_once(env, monkeypatch):
    """루프는 간격마다 깨어나지만 캐시가 신선한 동안은 AA 를 부르지 않는다 — 여러 바퀴에 받기 한 번."""
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    monkeypatch.setenv("AA_API_KEY", KEY)
    assert aa_bench.AUTO_REFRESH_INTERVAL <= aa_bench.CACHE_TTL
    task = asyncio.create_task(aa_bench.auto_refresh_loop(interval=0.01))
    try:
        for _ in range(200):
            await asyncio.sleep(0.01)
            if aa_bench.cache_path().exists() and len(calls) >= 1:
                break
        await asyncio.sleep(0.1)                     # 몇 바퀴 더 돈다
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert len(calls) == 1


async def test_a_failed_refresh_keeps_the_cache_and_logs_a_warning_without_the_key(env, monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    monkeypatch.setenv("AA_API_KEY", KEY)
    first = await aa_bench.refresh_once()
    before = aa_bench.cache_path().read_bytes()
    _age_cache(hours=25)
    aged = aa_bench.cache_path().read_bytes()
    # AA 가 오류 본문에 받은 키를 되돌려 주는 최악의 경우 — 화면 · 로그 어디에도 키가 없어야 한다
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls, status=401, text=f'{{"error": "invalid api key {KEY}"}}'))
    with caplog.at_level(logging.WARNING):
        res = await aa_bench.refresh_once()
    assert res["status"] == "stale" and res["models"] == first["models"] and res["error_kind"] == "http_401"
    assert KEY not in res["error"] and "[redacted]" in res["error"] and res["error"].startswith("AA api 401: ")
    assert aa_bench.cache_path().read_bytes() == aged and before != aged                 # 실패는 캐시를 덮지 않는다
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING and r.name == "nabla.aa_bench"]
    assert warnings and "http_401" in warnings[0].getMessage() and "keeping the cached data" in warnings[0].getMessage()
    assert KEY not in caplog.text and KEY not in _all_text(caplog.records)


async def test_a_failure_without_any_cache_says_so_and_still_hides_the_key(env, monkeypatch, caplog):
    monkeypatch.setenv("AA_API_KEY", KEY)
    monkeypatch.setattr(aa_bench, "_transport", _mock([], status=500, text=f"oops {KEY}"))
    with caplog.at_level(logging.WARNING):
        res = await aa_bench.get_models()
    assert res["status"] == "error" and res["models"] == [] and KEY not in json.dumps(res)
    assert "no cached data yet" in caplog.text and "http_500" in caplog.text and KEY not in caplog.text


async def test_no_key_means_the_feature_is_off_silently(env, monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    _write_cache(_cache_rows(("Test Model A", 1.0, 4.0)))          # 예전에 받아 둔 캐시가 있어도
    rows = [_row("r", _facts(combos={"test-model-a": _combo(None)}))]
    view = {"combos": [{"id": "h/e/test-model-a", "harness": "h", "endpoint": "e", "model": "test-model-a", "metered": True,
                        "auth_type": "api_key", "status": "active", "price": None}], "endpoints": [{"id": "e", "unverified": []}]}
    with caplog.at_level(logging.DEBUG):
        assert aa_prices.overlay_models(rows) is rows
        assert aa_prices.overlay_catalog(view) is view
        assert aa_prices.log_mismatches() == []
        res = await aa_bench.refresh_once()
    assert res["status"] == "ok" and not calls                     # 키가 없으면 받지 않는다(신선한 캐시는 그대로 답한다)
    assert not [r for r in caplog.records if r.name.startswith("nabla.aa_") and r.levelno >= logging.WARNING]


async def test_no_key_and_no_cache_is_still_not_an_error_for_the_loop(env, monkeypatch, caplog):
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    with caplog.at_level(logging.WARNING):
        res = await aa_bench.refresh_once()
    assert res["status"] == "no_key" and not calls
    assert not [r for r in caplog.records if r.name.startswith("nabla.aa_")]


def test_the_overlay_only_reads_the_cache(env, monkeypatch):
    monkeypatch.setenv("AA_API_KEY", KEY)
    monkeypatch.setattr(aa_bench, "_transport", _no_http())
    monkeypatch.setattr(aa_bench, "_sync_transport", _no_http())
    _write_cache(_cache_rows(("Test Model A", 1.0, 4.0)), fetched_at="2020-01-01T00:00:00+00:00")     # 아주 낡은 캐시도 받지 않고 읽기만 한다
    out = aa_prices.overlay_models([_row("r", _facts(combos={"test-model-a": _combo(None)}))])
    assert out[0]["catalog"]["combos"]["test-model-a"]["reference_price"]["fetched_at"] == "2020-01-01T00:00:00+00:00"


# ── 2. 키: 두 이름 · 값은 머리에만 ──────────────────────────────────────────
async def test_the_longer_key_name_works_and_the_settings_name_wins(env, monkeypatch):
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    monkeypatch.setenv("ARTIFICIAL_ANALYSIS_API_KEY", f"  {ALIAS_KEY}  ")
    assert aa_bench.api_key() == ALIAS_KEY and aa_bench.has_key()
    await aa_bench.get_models()
    assert calls[-1].headers["x-api-key"] == ALIAS_KEY
    monkeypatch.setenv("AA_API_KEY", KEY)
    assert aa_bench.api_key() == KEY                                   # Settings 의 칸(정본)이 이긴다
    monkeypatch.setenv("AA_API_KEY", "   ")
    assert aa_bench.api_key() == ALIAS_KEY                              # 빈 값은 없는 것이다


def test_the_scrub_hides_every_key_name_and_leaves_short_noise(env, monkeypatch):
    monkeypatch.setenv("AA_API_KEY", KEY)
    monkeypatch.setenv("ARTIFICIAL_ANALYSIS_API_KEY", ALIAS_KEY)
    text = aa_bench._scrub(f"a {KEY} b {ALIAS_KEY} c")
    assert KEY not in text and ALIAS_KEY not in text and text == "a [redacted] b [redacted] c"
    assert aa_bench._scrub(f"cut at 200 chars: {KEY[:10]}") == "cut at 200 chars: [redacted]"     # 잘린 본문 끝에 걸린 키의 앞부분
    # 보낸 키는 지금 환경에 없어도 걷는다 — 요청 뒤에 키를 바꿔 넣은 경우(환경만 보면 옛 키가 남는다)
    monkeypatch.setenv("AA_API_KEY", ROTATED_KEY)
    assert KEY in aa_bench._scrub(f"x {KEY} y")
    assert aa_bench._scrub(f"x {KEY} y {ROTATED_KEY}", KEY) == "x [redacted] y [redacted]"
    assert aa_bench._scrub(f"cut: {KEY[:12]}", KEY) == "cut: [redacted]"
    monkeypatch.setenv("AA_API_KEY", "k")
    assert aa_bench._scrub("keep this") == "keep this"


async def test_the_error_hides_the_key_that_was_sent_even_if_it_was_replaced_meanwhile(env, monkeypatch, caplog):
    """AA 가 오류 본문에 받은 키를 되돌려 주고, 그 요청이 오가는 사이에 키를 바꿔 넣었다(Settings 에서 회전) — 화면으로 가는 오류 문장 · 로그에 보낸 옛 키도
    새 키도 없다. 걷기가 지금 환경의 값만 보면 옛 키가 그대로 샌다(Codex 리뷰 P2)."""
    sent = []

    def handle(request):
        sent.append(request.headers["x-api-key"])
        monkeypatch.setenv("AA_API_KEY", ROTATED_KEY)                     # 응답이 오기 전에 키가 바뀐다
        return httpx.Response(401, text=f'{{"error": "invalid api key {request.headers["x-api-key"]}"}}')

    monkeypatch.setattr(aa_bench, "_transport", httpx.MockTransport(handle))
    monkeypatch.setenv("AA_API_KEY", KEY)
    with caplog.at_level(logging.WARNING):
        res = await aa_bench.get_models()
    assert sent == [KEY] and os.environ["AA_API_KEY"] == ROTATED_KEY
    assert res["status"] == "error" and res["error_kind"] == "http_401" and res["error"].startswith("AA api 401: ")
    assert KEY not in res["error"] and ROTATED_KEY not in res["error"] and "[redacted]" in res["error"]
    assert KEY not in caplog.text and ROTATED_KEY not in caplog.text


def _h11_chunk_error(key: str) -> str:
    """진짜 h11 파서가 키가 섞인 잘못된 chunk 머리를 읽고 내는 문장 — 실제 연결에서 httpx 는 이 문장을 `RemoteProtocolError` 에 그대로 싣는다."""
    import h11

    conn = h11.Connection(our_role=h11.CLIENT)
    conn.send(h11.Request(method="GET", target="/api/v2/data/llms/models", headers=[("Host", "artificialanalysis.ai")]))
    conn.send(h11.EndOfMessage())
    conn.receive_data(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + key.encode() + b"\r\n")
    try:
        while conn.next_event() is not h11.NEED_DATA:
            pass
    except h11.RemoteProtocolError as exc:
        return str(exc)
    raise AssertionError("h11 accepted a malformed chunk header")


class _BrokenChunks(httpx.SyncByteStream, httpx.AsyncByteStream):
    """머리는 200 으로 왔는데 본문을 읽다 잘못된 chunk 머리를 만난 응답 — 실제 연결에서 httpx 가 본문 읽기 중에 내는 그 예외를 낸다."""

    def __init__(self, message: str):
        self.message = message

    def __iter__(self):
        raise httpx.RemoteProtocolError(self.message)

    async def __aiter__(self):
        raise httpx.RemoteProtocolError(self.message)
        yield b""                                                          # 비동기 생성기로 만든다(여기까지 오지 않는다)


def _chunk_error_transport(message: str, sent: list, rotate: tuple[str, str]):
    def handle(request):
        sent.append(request.headers["x-api-key"])
        os.environ[rotate[0]] = rotate[1]                                  # 응답이 오기 전에 키가 바뀐다(값 복원은 monkeypatch 가 한다)
        return httpx.Response(200, headers={"Transfer-Encoding": "chunked"}, stream=_BrokenChunks(message))
    return httpx.MockTransport(handle)


def test_a_source_refresh_error_never_carries_the_key_it_sent(env, monkeypatch, caplog):
    """`profile_sources` 의 AA 갱신 — AA 가 받은 키를 잘못된 chunk 머리로 되돌려 줘 httpx 가 그 머리를 오류 문장에 담아도, 그 문장이 나가는 세 곳(로그 ·
    `_LAST_ERRORS` → 상태의 `error` · 반환 `error`)에 키가 없다. 키는 다른 이름(`ARTIFICIAL_ANALYSIS_API_KEY`)으로 넣고 요청이 오가는 사이에 바꿔 넣는다 —
    지금 환경만 걷으면 보낸 키가 남는다(Codex 리뷰 P2)."""
    from backend import profile_sources as ps

    message = _h11_chunk_error(ALIAS_KEY)
    assert ALIAS_KEY in message                                              # 걷지 않으면 그대로 새는 문장이다
    sent: list = []
    monkeypatch.setenv("ARTIFICIAL_ANALYSIS_API_KEY", ALIAS_KEY)
    monkeypatch.setattr(aa_bench, "_sync_transport", _chunk_error_transport(message, sent, ("ARTIFICIAL_ANALYSIS_API_KEY", ROTATED_KEY)))
    with caplog.at_level(logging.WARNING):
        res = ps.refresh_source("aa", force=True, now=1_760_000_000.0)
    status = ps.source_status("aa", now=1_760_000_000.0)
    assert sent == [ALIAS_KEY] and os.environ["ARTIFICIAL_ANALYSIS_API_KEY"] == ROTATED_KEY and res["refreshed"] is False
    sinks = {"returned": res["error"], "last_errors": ps._LAST_ERRORS["aa"], "status": status["error"], "log": caplog.text}
    for where, text in sinks.items():
        assert ALIAS_KEY not in text and ROTATED_KEY not in text and ALIAS_KEY[:12] not in text, where
    assert "RemoteProtocolError: illegal chunk header" in res["error"] and "[redacted]" in res["error"]
    assert "profile_sources refresh failed for aa" in caplog.text


def test_the_sync_fetch_turns_any_failure_into_a_scrubbed_error_without_the_original(env, monkeypatch):
    """`aa_bench.fetch_models_sync` — 이 모듈 밖에서 오류 문장을 쓰는 쪽이 부르는 문. 실패는 키를 걷은 `AAFetchError`(닫힌 어휘 `kind`)이고 원래 예외(키가
    든 문장)는 사슬로 따라가지 않는다."""
    message = _h11_chunk_error(KEY)
    sent: list = []
    monkeypatch.setenv("AA_API_KEY", KEY)
    monkeypatch.setattr(aa_bench, "_sync_transport", _chunk_error_transport(message, sent, ("AA_API_KEY", ROTATED_KEY)))
    with pytest.raises(aa_bench.AAFetchError) as info:
        aa_bench.fetch_models_sync()
    err = info.value
    assert sent == [KEY] and err.kind == "network" and str(err).startswith("RemoteProtocolError: illegal chunk header")
    assert KEY not in str(err) and ROTATED_KEY not in str(err) and "[redacted]" in str(err)
    assert err.__cause__ is None and err.__context__ is None


def _mock_network(key: str, *, asynchronous: bool = False):
    """진짜 httpx 전송(`HTTPTransport`) + 메모리 안의 httpcore 백엔드 — 소켓을 열지 않고 httpcore · h11 이 실제로 응답을 읽고 실제로 로그를 남긴다.
    응답은 200 머리 뒤에 키가 든 잘못된 chunk 머리다. httpx 의 전송은 네트워크 백엔드를 받지 않아 연결 풀을 갈아 끼운다."""
    import httpcore

    wire = [b"HTTP/1.1 200 OK\r\n", b"Transfer-Encoding: chunked\r\n", b"\r\n", key.encode() + b"\r\n"]
    if asynchronous:
        transport = httpx.AsyncHTTPTransport()
        transport._pool = httpcore.AsyncConnectionPool(network_backend=httpcore.AsyncMockBackend(wire))
    else:
        transport = httpx.HTTPTransport()
        transport._pool = httpcore.ConnectionPool(network_backend=httpcore.MockBackend(wire))
    return transport


def _transport_lines(records) -> list:
    """httpx · httpcore 의 줄 — 구현의 로거 표(`aa_bench.TRANSPORT_LOGGERS`)가 아니라 이름으로 고른다(표가 줄어도 시험이 속지 않게)."""
    return [r for r in records if r.name == "httpx" or r.name.startswith(("httpx.", "httpcore"))]


#: 시험의 망 봉인(`conftest._no_network`)은 루프백만 통과시킨다 — 주소를 루프백으로 두면 봉인을 그대로 두고 요청이 메모리 백엔드까지 간다(소켓은 열리지 않는다)
_LOOPBACK_AA_URL = "https://127.0.0.1:9/api/v2/data/llms/models"


def test_transport_debug_logs_never_carry_the_key_during_an_aa_request(env, monkeypatch, caplog):
    """httpcore 는 DEBUG 로 `receive_response_body.failed exception=RemoteProtocolError(...)` 를 남기는데, 잘못된 chunk 머리라면 그 머리의 날 바이트
    (되돌려 받은 키)가 그대로이고 그 줄은 `fetch_models_sync` 가 문장을 걷기 전에 나간다(Codex 리뷰 P2). 진짜 전송 · 메모리 백엔드(네트워크 0)로 그 줄이
    실제로 생기는 것을 먼저 보이고, AA 요청(`fetch_models_sync` · `profile_sources` 갱신)에서는 DEBUG 의 어떤 줄에도 키가 없음을 본다."""
    from backend import profile_sources as ps

    with caplog.at_level(logging.DEBUG):
        with httpx.Client(transport=_mock_network(ALIAS_KEY)) as client:
            with pytest.raises(httpx.RemoteProtocolError, match="illegal chunk header"):
                with client.stream("GET", "https://127.0.0.1:9/other") as resp:
                    resp.read()
    seen = _transport_lines(caplog.records)
    assert any(r.name == "httpcore.http11" and ALIAS_KEY in r.getMessage() and "receive_response_body.failed" in r.getMessage() for r in seen)
    caplog.clear()                                                         # 위는 AA 가 아닌 요청이다 — 거르지 않으면 이 줄이 키를 싣고, 다른 요청의 줄은 그대로 남는다

    monkeypatch.setattr(aa_bench, "AA_URL", _LOOPBACK_AA_URL)
    monkeypatch.setenv("ARTIFICIAL_ANALYSIS_API_KEY", ALIAS_KEY)
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock_network(ALIAS_KEY))
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(aa_bench.AAFetchError) as info:
            aa_bench.fetch_models_sync()
        monkeypatch.setattr(aa_bench, "_sync_transport", _mock_network(ALIAS_KEY))      # 클라이언트가 닫을 때 전송도 닫힌다 — 새 것으로
        res = ps.refresh_source("aa", force=True, now=1_760_000_000.0)
    # 요청이 정말 메모리 백엔드까지 가서 h11 이 그 머리를 읽었다(봉인에 막힌 ConnectError 가 아니다)
    assert info.value.kind == "network" and str(info.value).startswith("RemoteProtocolError: illegal chunk header")
    assert res["refreshed"] is False and "RemoteProtocolError: illegal chunk header" in res["error"]
    assert not _transport_lines(caplog.records)                            # AA 요청이 도는 동안의 전송 줄은 버린다
    for record in caplog.records:
        text = record.getMessage() + (str(record.exc_info) if record.exc_info else "")
        assert ALIAS_KEY not in text and ALIAS_KEY[:12] not in text, record.name
    assert ALIAS_KEY not in caplog.text and ALIAS_KEY not in res["error"]
    assert aa_bench._IN_AA_REQUEST.get() is False                          # 요청이 끝나면 표지가 풀린다


async def test_transport_debug_logs_never_carry_the_key_during_a_benchmarks_refresh(env, monkeypatch, caplog):
    """화면용 받기(`get_models`)도 같다 — 진짜 비동기 전송 · 메모리 백엔드, DEBUG 에서 어떤 줄에도 키가 없다."""
    monkeypatch.setattr(aa_bench, "AA_URL", _LOOPBACK_AA_URL)
    monkeypatch.setenv("AA_API_KEY", KEY)
    monkeypatch.setattr(aa_bench, "_transport", _mock_network(KEY, asynchronous=True))
    with caplog.at_level(logging.DEBUG):
        res = await aa_bench.get_models()
    assert res["status"] == "error" and res["error_kind"] == "network" and KEY not in res["error"]
    assert "illegal chunk header" in res["error"] and "[redacted]" in res["error"]       # 메모리 백엔드까지 갔다(봉인에 막히지 않았다)
    assert not _transport_lines(caplog.records)
    for record in caplog.records:
        text = record.getMessage() + (str(record.exc_info) if record.exc_info else "")
        assert KEY not in text and KEY[:12] not in text, record.name
    assert aa_bench._IN_AA_REQUEST.get() is False


async def test_the_benchmarks_refresh_hides_a_key_echoed_in_a_malformed_chunk_header(env, monkeypatch, caplog):
    """화면용 받기(`get_models`, Benchmarks 의 Details)도 같은 오류 문장에서 보낸 키와 바뀐 키를 걷는다."""
    message = _h11_chunk_error(KEY)
    sent: list = []
    monkeypatch.setenv("AA_API_KEY", KEY)
    monkeypatch.setattr(aa_bench, "_transport", _chunk_error_transport(message, sent, ("AA_API_KEY", ROTATED_KEY)))
    with caplog.at_level(logging.WARNING):
        res = await aa_bench.get_models()
    assert sent == [KEY] and res["status"] == "error" and res["error_kind"] == "network"
    assert KEY not in res["error"] and ROTATED_KEY not in res["error"] and "[redacted]" in res["error"]
    assert KEY not in caplog.text and ROTATED_KEY not in caplog.text


# ── 3. 채우기: 공식 단가가 없는 종량 조합만 ─────────────────────────────────────
def test_only_unpriced_metered_combos_get_a_reference_price(env, monkeypatch):
    monkeypatch.setenv("AA_API_KEY", KEY)
    _write_cache(_cache_rows(("Test Model A", 1.25, 2.5), ("Test Model B", 3.0, 9.0), ("Test Model C", 1.0, 2.0),
                             ("Test Model D", 1.0, 2.0), ("Test Model E", 1.0, 2.0), ("Test Model F", 1.0, 2.0)))
    combos = {
        "test-model-a": _combo(None),                                                        # 단가 없음 → 채운다
        "test-model-b": _combo({"input": None, "cached_input": None, "output": None}),      # 세 칸이 다 비었다 → 채운다
        "test-model-c": _combo({"input": 1.0, "cached_input": None, "output": None}),       # 반쪽 공식 단가 → AA 와 섞지 않는다
        "test-model-d": _combo({"status": "routed", "note": "billed at the routed model's rate"}),   # 사람이 적은 표지 → 그대로
        "test-model-e": _combo(None, status="retired"),                                    # 은퇴 → 그대로
        "test-model-f": _combo({"input": 1.0, "cached_input": 0.1, "output": 2.0}),         # 공식 단가 → 채우지 않고 견준다
        "test-model-z": _combo(None),                                                        # AA 에 없는 모델 → 그대로
    }
    rows = [_row("r", _facts(combos=combos))]
    frozen = copy.deepcopy(rows)
    out = aa_prices.overlay_models(rows)
    assert rows == frozen                                                                      # 받은 행은 고치지 않는다(카탈로그 캐시가 같은 객체를 쥔다)
    got = out[0]["catalog"]["combos"]
    for model in ("test-model-a", "test-model-b"):
        ref = got[model]["reference_price"]
        assert ref["source"] == "artificialanalysis" and ref["source_url"] == AA_URL and ref["source_label"] == "Artificial Analysis"
        assert ref["fetched_at"] == "2026-10-28T00:00:00+00:00" and ref["cached_input"] is None
        assert got[model]["price"] == combos[model]["price"] and "price_check" not in got[model]      # 공식 칸은 그대로다
    assert (got["test-model-a"]["reference_price"]["input"], got["test-model-a"]["reference_price"]["output"]) == (1.25, 2.5)
    assert got["test-model-a"]["reference_price"]["aa_model"] == "Test Model A"
    for model in ("test-model-c", "test-model-d", "test-model-e", "test-model-z"):
        assert got[model] is combos[model], model
    assert "reference_price" not in got["test-model-f"] and got["test-model-f"]["price_check"]["mismatch"] is False
    assert out[0]["pricing"] is None                                                            # 비용 계산이 읽는 표는 손대지 않는다


@pytest.mark.parametrize("facts", [
    _facts(metered=False, auth="subscription", combos={}),                       # 구독
    _facts(metered=False, auth="none", combos={}),                               # 로컬
    _facts(metered=None, auth="none", unverified=("auth_type", "metered"), combos={}),   # 에이전트가 고르는 모델 — 카탈로그가 종량인지 모른다
    _facts(metered=True, auth="api_key", unverified=("metered",), combos={}),    # 종량이라고 적혔어도 확인 못 한 끝점
])
def test_subscription_local_and_unverified_rows_are_never_touched(env, monkeypatch, facts):
    monkeypatch.setenv("AA_API_KEY", KEY)
    _write_cache(_cache_rows(("Test Model A", 1.0, 2.0), ("Test Model F", 9.0, 9.0)))
    facts["combos"] = {"test-model-a": _combo(None), "test-model-f": _combo({"input": 1.0, "cached_input": None, "output": 2.0})}
    rows = [_row("r", facts)]
    assert aa_prices.overlay_models(rows)[0] is rows[0]
    view = {"combos": [{"id": f"h/e/{m}", "harness": "h", "endpoint": "e", "model": m, "metered": facts["metered"],
                        "auth_type": facts["auth_type"], "status": "active", "price": c["price"]} for m, c in facts["combos"].items()],
            "endpoints": [{"id": "e", "unverified": facts["endpoint_unverified"]}]}
    out = aa_prices.overlay_catalog(view)
    assert all(a is b for a, b in zip(out["combos"], view["combos"]))


def test_a_row_with_a_hand_written_price_table_is_left_alone(env, monkeypatch):
    monkeypatch.setenv("AA_API_KEY", KEY)
    _write_cache(_cache_rows(("Test Model A", 1.0, 2.0)))
    rows = [_row("r", _facts(combos={"test-model-a": _combo(None)}), pricing={"input_per_mtok": 3.0, "output_per_mtok": 6.0})]
    assert aa_prices.overlay_models(rows)[0] is rows[0]
    catalog_priced = [_row("r", _facts(combos={"test-model-a": _combo(None)}), pricing={"catalog": True, "currency": "USD"})]
    assert "reference_price" in aa_prices.overlay_models(catalog_priced)[0]["catalog"]["combos"]["test-model-a"]


def test_a_doubtful_match_gives_no_price(env, monkeypatch):
    """effort 변형끼리 단가가 갈리거나 같은 이름에 행이 둘이면 어느 것이 그 모델의 단가인지 모른다 — 싣지 않는다."""
    monkeypatch.setenv("AA_API_KEY", KEY)
    split = aa_bench._normalize(_payload(_aa_row("Test Model A (High)", 1.0, 2.0, slug="test-model-a-high"),
                                         _aa_row("Test Model A (Low)", 1.5, 2.0, slug="test-model-a-low"),
                                         _aa_row("Test Model B (High)", 2.0, 4.0, slug="test-model-b-high"),
                                         _aa_row("Test Model B (Low)", 2.0, 4.0, slug="test-model-b-low")))
    _write_cache(split)
    out = aa_prices.overlay_models([_row("r", _facts(combos={"test-model-a": _combo(None), "test-model-b": _combo(None)}))])
    got = out[0]["catalog"]["combos"]
    assert "reference_price" not in got["test-model-a"]
    assert (got["test-model-b"]["reference_price"]["input"], got["test-model-b"]["reference_price"]["aa_model"]) == (2.0, "Test Model B")


def test_unmeasured_aa_prices_fill_nothing(env, monkeypatch):
    monkeypatch.setenv("AA_API_KEY", KEY)
    _write_cache(_cache_rows(("Test Model A", 0.0, 0.0)))               # AA 의 0.0 은 "못 쟀다" 다
    rows = [_row("r", _facts(combos={"test-model-a": _combo(None)}))]
    assert aa_prices.overlay_models(rows)[0] is rows[0]


# ── 4. 어긋남 ──────────────────────────────────────────────────────────────
def _priced_rows(p_in=1.0, p_out=4.0, *, model="test-model-a", endpoint="e"):
    return [_row("r", _facts(combos={model: _combo({"input": p_in, "cached_input": None, "output": p_out})}, endpoint=endpoint))]


def test_a_price_far_from_the_catalog_is_flagged_and_logged_once(env, monkeypatch, caplog):
    monkeypatch.setenv("AA_API_KEY", KEY)
    _write_cache(_cache_rows(("Test Model A", 1.25, 4.0)))                # 입력이 25% 다르다
    with caplog.at_level(logging.WARNING):
        first = aa_prices.overlay_models(_priced_rows())
        aa_prices.overlay_models(_priced_rows())
        aa_prices.log_mismatches()
    check = first[0]["catalog"]["combos"]["test-model-a"]["price_check"]
    assert check["mismatch"] is True and check["fields"] == ["input"] and check["diff_pct"] == {"input": 25.0, "output": 0.0}
    assert check["threshold_pct"] == 10.0 and check["official"] == {"input": 1.0, "output": 4.0}
    assert check["source"] == "artificialanalysis" and check["source_url"] == AA_URL
    assert first[0]["catalog"]["combos"]["test-model-a"]["price"] == {"input": 1.0, "cached_input": None, "output": 4.0}
    lines = [r.getMessage() for r in caplog.records if r.name == "nabla.aa_prices"]
    assert len(lines) == 1 and "h/e/test-model-a" in lines[0] and "more than 10%" in lines[0] and KEY not in caplog.text


def test_a_small_difference_is_not_a_mismatch(env, monkeypatch, caplog):
    monkeypatch.setenv("AA_API_KEY", KEY)
    _write_cache(_cache_rows(("Test Model A", 1.05, 4.2)))                # 5% — 기본 문턱 아래
    with caplog.at_level(logging.WARNING):
        check = aa_prices.overlay_models(_priced_rows())[0]["catalog"]["combos"]["test-model-a"]["price_check"]
    assert check["mismatch"] is False and check["fields"] == []
    assert not [r for r in caplog.records if r.name.startswith("nabla.aa_")]


@pytest.mark.parametrize("raw,expected,flagged", [("30", 30.0, False), ("20%", 20.0, True), ("0", 0.0, True),
                                                  ("lots", 10.0, True), ("-5", 10.0, True), ("5000", 10.0, True)])
def test_the_threshold_is_configurable(env, monkeypatch, caplog, raw, expected, flagged):
    monkeypatch.setenv("AA_API_KEY", KEY)
    monkeypatch.setenv(aa_prices.THRESHOLD_ENV, raw)
    _write_cache(_cache_rows(("Test Model A", 1.25, 4.0)))
    with caplog.at_level(logging.WARNING):
        check = aa_prices.overlay_models(_priced_rows())[0]["catalog"]["combos"]["test-model-a"]["price_check"]
    assert aa_prices.threshold_pct() == expected and check["threshold_pct"] == expected and check["mismatch"] is flagged
    if expected == aa_prices.DEFAULT_THRESHOLD_PCT and raw not in ("10",):
        assert aa_prices.THRESHOLD_ENV in caplog.text and raw not in caplog.text.replace(aa_prices.THRESHOLD_ENV, "")


def test_the_threshold_is_judged_on_the_unrounded_difference(env, monkeypatch):
    """문턱은 반올림하지 않은 차이로 잰다 — 10.01% 는 10% 문턱을 넘는다(소수 첫째 자리로 반올림하면 10.0 이 되어 놓쳤다, Codex 리뷰 P3). 딱 10% 는 넘지 않는다
    (1.1 대 1.0 은 부동소수로 10.000000000000009% 다). 반올림은 보이는 `diff_pct` 에만 한다."""
    monkeypatch.setenv("AA_API_KEY", KEY)
    _write_cache(_cache_rows(("Test Model A", 1.1001, 4.0), ("Test Model B", 1.1, 4.0)))
    over = aa_prices.overlay_models(_priced_rows(model="test-model-a"))[0]["catalog"]["combos"]["test-model-a"]["price_check"]
    assert over["threshold_pct"] == 10.0 and over["mismatch"] is True and over["fields"] == ["input"]
    assert over["diff_pct"] == {"input": 10.01, "output": 0.0}
    edge = aa_prices.overlay_models(_priced_rows(model="test-model-b"))[0]["catalog"]["combos"]["test-model-b"]["price_check"]
    assert edge["mismatch"] is False and edge["fields"] == [] and edge["diff_pct"] == {"input": 10.0, "output": 0.0}


def _peaky_catalog(monkeypatch):
    monkeypatch.setattr(model_catalog, "load", lambda *a, **k: type("Cat", (), {"endpoints": {
        "peaky": {"peak": {"multiplier": 2.0, "utc_windows": [["00:00", "08:00"]]}}, "flat": {}}})())


def test_a_peak_priced_endpoint_matches_either_rate_pair(env, monkeypatch):
    """시간대 요금(피크 x2)이 있는 끝점 — AA 가 피크 단가를 싣는 일이 있어 비피크 단가 쌍과 피크 단가 쌍 가운데 맞는 쪽이면 어긋남이 아니다."""
    monkeypatch.setenv("AA_API_KEY", KEY)
    _write_cache(_cache_rows(("Test Model A", 2.0, 8.0)))
    _peaky_catalog(monkeypatch)
    peak = aa_prices.overlay_models(_priced_rows(endpoint="peaky"))[0]["catalog"]["combos"]["test-model-a"]["price_check"]
    assert peak["mismatch"] is False and peak["peak_multiplier"] == 2.0 and peak["basis"] == "peak"
    assert peak["diff_pct"] == {"input": 0.0, "output": 0.0}
    flat = aa_prices.overlay_models(_priced_rows(endpoint="flat"))[0]["catalog"]["combos"]["test-model-a"]["price_check"]
    assert flat["mismatch"] is True and flat["peak_multiplier"] is None and flat["basis"] == "base"


def test_input_and_output_are_compared_at_the_same_rate(env, monkeypatch, caplog):
    """공식 1/4 대 AA 1/8 — 입력은 비피크 단가와, 출력은 피크 단가와 맞지만 한 쌍으로는 어느 쪽에도 맞지 않는다: 어긋남이다(Codex 리뷰 P2).
    비피크 쌍(입력 0% · 출력 100%)보다 피크 쌍(입력 50% · 출력 0%)이 덜 어긋나 그 쌍으로 보인다."""
    monkeypatch.setenv("AA_API_KEY", KEY)
    _write_cache(_cache_rows(("Test Model A", 1.0, 8.0)))
    _peaky_catalog(monkeypatch)
    with caplog.at_level(logging.WARNING):
        check = aa_prices.overlay_models(_priced_rows(1.0, 4.0, endpoint="peaky"))[0]["catalog"]["combos"]["test-model-a"]["price_check"]
    assert check["mismatch"] is True and check["basis"] == "peak" and check["fields"] == ["input"]
    assert check["diff_pct"] == {"input": 50.0, "output": 0.0} and check["official"] == {"input": 1.0, "output": 4.0}
    lines = [r.getMessage() for r in caplog.records if r.name == "nabla.aa_prices"]
    assert len(lines) == 1 and "x2 peak rate" in lines[0]


def test_a_dated_price_step_is_compared_from_its_first_day(env, monkeypatch):
    monkeypatch.setenv("AA_API_KEY", KEY)
    _write_cache(_cache_rows(("Test Model A", 2.0, 8.0)))
    price = {"input": 1.0, "cached_input": None, "output": 4.0,
             "steps": [{"from": "2000-01-01", "input": 2.0, "output": 8.0}, {"from": "2999-01-01", "input": 9.0, "output": 9.0}]}
    rows = [_row("r", _facts(combos={"test-model-a": _combo(price)}))]
    check = aa_prices.overlay_models(rows)[0]["catalog"]["combos"]["test-model-a"]["price_check"]
    assert check["official"] == {"input": 2.0, "output": 8.0} and check["mismatch"] is False


# ── 5. 두 보기와 API ───────────────────────────────────────────────────────
@pytest.fixture
def app(env, monkeypatch):
    root = env
    shutil.copytree(REPO_ROOT / "registry", root / "registry")
    (root / "structures").mkdir()
    monkeypatch.setattr(storage, "root", lambda: root)
    monkeypatch.setattr(storage, "structures_dir", lambda: root / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: root / "registry")
    monkeypatch.setattr(harness_catalog.shutil, "which", lambda *a, **k: "C:/fake/claude.exe")
    availability.clear_cache()
    from backend.main import create_app

    return create_app()


GATEWAY = {"harness": "claude-code", "id": "aa-gateway", "label": "AA gateway", "base_url": "https://gw.example.com/anthropic",
           "api_key_env": "AA_GATEWAY_TEST_KEY",
           "models": [{"model": "gw-priced", "price": {"input": 1.0, "cached_input": 0.1, "output": 3.0}}, {"model": "gw-unpriced"}]}


@pytest.mark.human_api
async def test_the_api_views_carry_reference_prices_mismatches_and_attribution_but_never_the_key(app, monkeypatch, caplog):
    monkeypatch.setattr(aa_bench, "_transport", _no_http())
    rows = storage.list_models()
    held = {name for r in rows if (r.get("catalog") or {}).get("metered") is not True for name in (r.get("catalog") or {}).get("combos") or {}}
    assert held                                                       # 구독 · 로컬 · 에이전트 관리 행의 모델 이름 — AA 에 같은 이름을 넣어 둔다
    _write_cache(_cache_rows(("gw-unpriced", 0.5, 1.5), ("gw-priced", 2.0, 3.0), *((name, 7.0, 7.0) for name in sorted(held))))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.post("/api/registry/model-catalog/endpoints", json=GATEWAY)).status_code == 200
        off = (await c.get("/api/registry/models")).text
        assert "reference_price" not in off and "price_check" not in off          # 키가 없으면 아무것도 얹지 않는다
        monkeypatch.setenv("AA_API_KEY", KEY)
        with caplog.at_level(logging.WARNING):
            models = await c.get("/api/registry/models")
            flat = await c.get("/api/registry/model-catalog")
    assert models.status_code == flat.status_code == 200
    assert KEY not in models.text and KEY not in flat.text and KEY not in caplog.text
    by_id = {r["id"]: r for r in models.json()}
    gateway = by_id["claude-code-aa-gateway"]["catalog"]["combos"]
    ref = gateway["gw-unpriced"]["reference_price"]
    assert (ref["input"], ref["output"], ref["source"], ref["source_url"]) == (0.5, 1.5, "artificialanalysis", AA_URL)
    assert gateway["gw-unpriced"].get("price") is None
    assert gateway["gw-priced"]["price_check"]["mismatch"] is True and gateway["gw-priced"]["price"]["input"] == 1.0
    assert by_id["claude-code-aa-gateway"]["pricing"]["input_per_mtok"] == 1.0                   # 비용 표는 공식 단가 그대로
    assert "gw-unpriced" not in (by_id["claude-code-aa-gateway"]["pricing"].get("submodels") or {})
    for r in by_id.values():                                                                       # 구독 · 로컬 · 에이전트 관리 행에는 AA 가 없다
        if (r.get("catalog") or {}).get("metered") is not True:
            assert "reference_price" not in json.dumps(r) and "price_check" not in json.dumps(r), r["id"]
    body = flat.json()
    assert body["price_reference"] == {"source": "artificialanalysis", "label": "Artificial Analysis", "url": AA_URL,
                                       "fetched_at": "2026-10-28T00:00:00+00:00", "threshold_pct": 10.0}
    combos = {c["id"]: c for c in body["combos"]}
    assert combos["claude-code/aa-gateway/gw-unpriced"]["reference_price"]["source_url"] == AA_URL
    for c in body["combos"]:
        if c.get("metered") is not True:
            assert "reference_price" not in c and "price_check" not in c, c["id"]
    assert "claude-code/aa-gateway/gw-priced" in caplog.text                                     # 어긋남은 로그에도 한 줄
    # 서버 안의 읽기(비용 계산 · 러너가 쓰는 목록)에는 얹지 않는다 — 보기에만 있다
    assert "reference_price" not in json.dumps(storage.list_models())


async def test_tokens_and_other_machine_callers_never_get_artificial_analysis_numbers(app, monkeypatch):
    """AA 는 에이전트 청중에게 내지 않는 출처다(`agent_profiles.SOURCES_META["aa"]`) — Bearer 토큰(에이전트 · 스크립트)의 응답은 카탈로그 그대로다."""
    monkeypatch.setattr(aa_bench, "_transport", _no_http())
    _write_cache(_cache_rows(("gw-unpriced", 0.5, 1.5)))
    monkeypatch.setenv("AA_API_KEY", KEY)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:      # 기본 시험 클라이언트는 Bearer 토큰이다
        assert (await c.post("/api/registry/model-catalog/endpoints", json=GATEWAY)).status_code == 200
        models = await c.get("/api/registry/models")
        flat = await c.get("/api/registry/model-catalog")
    assert models.status_code == flat.status_code == 200
    for text in (models.text, flat.text):
        assert "reference_price" not in text and "price_check" not in text and "price_reference" not in text and KEY not in text


@pytest.mark.human_api
async def test_the_settings_key_list_never_shows_any_part_of_the_key(app, monkeypatch):
    monkeypatch.setenv("AA_API_KEY", KEY)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        res = await c.get("/api/settings/api-keys")
    assert res.status_code == 200 and KEY not in res.text and KEY[-4:] not in res.text
    row = next(k for k in res.json()["keys"] if k["env"] == "AA_API_KEY")
    assert row["configured"] is True and row["masked"] is None and row["via_alias"] is False
