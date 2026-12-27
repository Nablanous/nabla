"""AA 벤치마크 미러(aa_bench) 검증 — 캐시 상태기계·정규화 관용·키 부재 처리.

엔드포인트는 아직 미배선 — get_models() 를 직접 검증(TestClient 없음).
httpx.MockTransport 를 _transport 로 주입(openai_compat 테스트 패턴).
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend import aa_bench, storage


@pytest.fixture
def env(tmp_path, monkeypatch):
    # aa_bench 는 registry 를 안 쓰므로 runs_dir 만 격리(test_benchmarks 픽스처 축소판)
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.delenv("AA_API_KEY", raising=False)
    # 실제 .env 의 키 주입 차단 — 테스트는 명시 setenv 만
    monkeypatch.setattr(aa_bench, "load_env", lambda: None)
    monkeypatch.setattr(aa_bench, "_transport", None)
    # asyncio.Lock 은 최초 사용 이벤트 루프에 묶임 — 테스트별 새 루프에 맞춰 리셋
    monkeypatch.setattr(aa_bench, "_fetch_lock", asyncio.Lock())
    return tmp_path


def _payload():
    return {"data": [
        {
            "name": "Test One",
            "slug": "test-one",
            "model_creator": {"name": "TestLab"},
            "release_date": "2026-01-15",
            "context_window_tokens": 1000000,
            "reasoning_model": True,
            "open_weights": False,
            "evaluations": {
                "artificial_analysis_intelligence_index": 62.5,
                "artificial_analysis_agentic_index": 55.1,
                "artificial_analysis_coding_index": 48.0,
                "artificial_analysis_math_index": 71.2,
                "mmlu_pro": 0.84,
                "gpqa": 0.71,
                "custom_eval": 0.5,
                "vibes": "높음",     # 비숫자 → evals 제외
                "passed": True,      # bool → 숫자 오인 금지
            },
            "pricing": {
                "price_1m_input_tokens": 2.0,
                "price_1m_output_tokens": 10.0,
                "price_1m_blended_3_to_1": 4.0,
            },
            "median_output_tokens_per_second": 80.5,
            "median_time_to_first_token_seconds": 0.62,
        },
        {"name": "Bare Model", "model_creator": "solo-lab"},  # 필드 대부분 부재
        {"slug": "no-name"},                                  # name 없음 → skip
    ]}


def _mock(calls, status=200, payload=None):
    def handle(request):
        calls.append(request)
        return httpx.Response(status, json=payload if payload is not None else _payload())
    return httpx.MockTransport(handle)


def _boom(exc):
    def handle(request):
        raise exc
    return httpx.MockTransport(handle)


def _age_cache(hours=25):
    """캐시 fetched_at 을 과거로 되감아 TTL 만료 상태로 만든다."""
    p = aa_bench.cache_path()
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["fetched_at"] = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


async def test_no_key_no_cache(env):
    """키 없음의 안내는 키를 넣는 자리(Settings › API keys)를 말한다(S19) — 그 칸은 재시작 없이 먹으므로 재시작을 말하지 않고,
    설치본에는 레포의 .env 가 없으므로 파일을 가리키지 않는다. Benchmarks 의 키 없음 카드와 같은 말이다."""
    res = await aa_bench.get_models()
    assert res["status"] == "no_key"
    assert res["models"] == []
    assert res["error"] == "No AA_API_KEY — add it in Settings › API keys"
    assert "Settings › API keys" in res["error"]
    assert "restart the backend" not in res["error"] and ".env" not in res["error"]


async def test_live_fetch_normalizes_and_caches(env, monkeypatch):
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    monkeypatch.setenv("AA_API_KEY", "k-test")
    res = await aa_bench.get_models()
    assert res["status"] == "ok" and res["source"] == "live" and res["error"] is None
    assert calls[0].headers["x-api-key"] == "k-test"
    assert len(res["models"]) == 2  # name 없는 항목 skip
    r = res["models"][0]
    assert r["name"] == "Test One" and r["slug"] == "test-one" and r["creator"] == "TestLab"
    assert r["intelligence_index"] == 62.5 and r["agentic_index"] == 55.1
    assert r["coding_index"] == 48.0 and r["math_index"] == 71.2
    assert r["output_tps"] == 80.5 and r["ttft_s"] == 0.62
    assert (r["price_in"], r["price_out"], r["price_blended"]) == (2.0, 10.0, 4.0)
    assert r["reasoning_model"] is True and r["open_weights"] is False
    assert r["context_window_tokens"] == 1000000.0
    assert r["evals"]["mmlu_pro"] == 0.84 and r["evals"]["custom_eval"] == 0.5
    assert "vibes" not in r["evals"] and "passed" not in r["evals"]
    assert not any(k.startswith("artificial_analysis_") for k in r["evals"])  # 지수는 전용 컬럼
    doc = json.loads(aa_bench.cache_path().read_text(encoding="utf-8"))
    assert doc["models"] == res["models"] and doc["fetched_at"] == res["fetched_at"]


async def test_cache_hit_within_ttl(env, monkeypatch):
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    monkeypatch.setenv("AA_API_KEY", "k")
    first = await aa_bench.get_models()
    res = await aa_bench.get_models()
    assert len(calls) == 1  # 재호출 없음
    assert res["status"] == "ok" and res["source"] == "cache"
    assert res["fetched_at"] == first["fetched_at"] and res["models"] == first["models"]


async def test_refresh_bypasses_cache(env, monkeypatch):
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    monkeypatch.setenv("AA_API_KEY", "k")
    await aa_bench.get_models()
    res = await aa_bench.get_models(refresh=True)
    assert len(calls) == 2
    assert res["status"] == "ok" and res["source"] == "live"


async def test_ttl_expiry_refetches(env, monkeypatch):
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    monkeypatch.setenv("AA_API_KEY", "k")
    await aa_bench.get_models()
    _age_cache(hours=25)
    res = await aa_bench.get_models()
    assert len(calls) == 2
    assert res["source"] == "live"


async def test_stale_if_error_serves_cache(env, monkeypatch):
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    monkeypatch.setenv("AA_API_KEY", "k")
    first = await aa_bench.get_models()
    _age_cache(hours=25)
    monkeypatch.setattr(aa_bench, "_transport", _boom(httpx.ConnectError("연결 실패")))
    res = await aa_bench.get_models()
    assert res["status"] == "stale" and "연결 실패" in res["error"]
    assert res["models"] == first["models"]
    # 500 응답도 동일 — refresh 강제여도 캐시 보존
    monkeypatch.setattr(aa_bench, "_transport", _mock([], status=500, payload={"err": 1}))
    res = await aa_bench.get_models(refresh=True)
    assert res["status"] == "stale" and "500" in res["error"]
    assert res["models"] == first["models"]


async def test_error_when_no_cache(env, monkeypatch):
    monkeypatch.setenv("AA_API_KEY", "k")
    monkeypatch.setattr(aa_bench, "_transport", _boom(httpx.ConnectError("다운")))
    res = await aa_bench.get_models()
    assert res["status"] == "error" and res["models"] == []
    assert "다운" in res["error"]


async def test_no_key_but_cache_exists(env, monkeypatch):
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    monkeypatch.setenv("AA_API_KEY", "k")
    await aa_bench.get_models()
    monkeypatch.delenv("AA_API_KEY")
    fresh = await aa_bench.get_models()  # 신선 캐시 → 키 검사 전에 서빙
    assert fresh["status"] == "ok" and fresh["source"] == "cache"
    forced = await aa_bench.get_models(refresh=True)  # 키 없이는 갱신 불가 → 캐시 유지
    assert forced["status"] == "ok" and forced.get("key_missing") is True
    assert len(calls) == 1


async def test_corrupt_cache_treated_as_missing(env):
    p = aa_bench.cache_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{{{ 깨진 json", encoding="utf-8")
    res = await aa_bench.get_models()
    assert res["status"] == "no_key"


def test_normalize_tolerance():
    # {"data": [...]} 래퍼 + creator 문자열/객체 + 필드 부재 + bool 거부
    rows = aa_bench._normalize({"data": [
        {"name": "A", "model_creator": "solo"},
        {"name": "B", "model_creator": {"name": "Lab"}, "reasoning_model": "yes",
         "evaluations": {"gpqa": 0.5}, "pricing": {"price_1m_input_tokens": True}},
    ]})
    assert rows[0]["creator"] == "solo"
    assert rows[0]["price_blended"] is None and rows[0]["evals"] == {}
    assert rows[1]["creator"] == "Lab"
    assert rows[1]["reasoning_model"] is None  # bool 아니면 None
    assert rows[1]["evals"] == {"gpqa": 0.5}
    assert rows[1]["price_in"] is None  # bool 가격 거부
    # top-level 리스트도 허용
    assert aa_bench._normalize([{"name": "C"}])[0]["name"] == "C"
    # 리스트가 아니면 오류
    with pytest.raises(ValueError):
        aa_bench._normalize({"models": []})
    assert aa_bench._num(True) is None and aa_bench._num("3") is None and aa_bench._num(3) == 3.0


async def test_auto_refresh_loop(env, monkeypatch):
    """D42 백그라운드 갱신 — 첫 주기에 fetch(캐시 없음), 이후는 신선 캐시라 no-op."""
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    monkeypatch.setenv("AA_API_KEY", "k")
    task = asyncio.create_task(aa_bench.auto_refresh_loop(interval=0.02))
    await asyncio.sleep(0.15)
    task.cancel()
    assert len(calls) == 1


def _seed_models(n):
    """n 행짜리 캐시를 심는다(정상 응답 경로로 쓴 뒤 나이를 되감는 대신 파일을 직접 쓴다)."""
    rows = [{"name": f"Old{i}", "slug": f"old{i}", "intelligence_index": 10.0 + i} for i in range(n)]
    aa_bench._save_cache(rows)
    return rows


async def test_an_empty_answer_never_wipes_the_cache_even_on_a_manual_refresh(env, monkeypatch):
    """`{"data": []}` 는 예외 없이 캐시를 0행으로 덮고 "받음" 으로 보고됐다(화면 Refresh·백그라운드 루프도 같은 파일을 쓴다)."""
    monkeypatch.setenv("AA_API_KEY", "k")
    monkeypatch.setattr(aa_bench, "_transport", _mock([]))
    first = await aa_bench.get_models()
    monkeypatch.setattr(aa_bench, "_transport", _mock([], payload={"data": []}))
    res = await aa_bench.get_models(refresh=True)
    assert res["status"] == "stale" and res["models"] == first["models"] and res["error"]
    assert json.loads(aa_bench.cache_path().read_text(encoding="utf-8"))["models"] == first["models"]
    monkeypatch.setattr(aa_bench, "_transport", _mock([], payload={"data": [{"name": "Hollow", "slug": "h"}]}))    # 점수가 하나도 없는 껍데기
    assert (await aa_bench.get_models(refresh=True))["status"] == "stale"


async def test_a_much_smaller_answer_is_refused_in_the_background_but_a_human_refresh_may_take_it(env, monkeypatch):
    monkeypatch.setenv("AA_API_KEY", "k")
    _seed_models(46)
    _age_cache(hours=25)
    small = {"data": [{"name": f"New{i}", "slug": f"new{i}", "evaluations": {"artificial_analysis_intelligence_index": 20.0 + i}} for i in range(20)]}
    monkeypatch.setattr(aa_bench, "_transport", _mock([], payload=small))
    res = await aa_bench.get_models()
    assert res["status"] == "stale" and len(res["models"]) == 46 and "smaller" in res["error"]      # 쪽 나눔·잘린 응답을 조용히 받지 않는다
    res = await aa_bench.get_models(refresh=True)                                                   # 사람이 누른 새로고침은 비율 검사를 건너뛴다
    assert res["status"] == "ok" and res["source"] == "live" and len(res["models"]) == 20


def _rescored(n: int, indexed: int) -> dict:
    """지수를 앞의 `indexed` 행에만 낸 응답 — AA 가 지수를 새 판으로 다시 매긴 뒤의 모양(코딩 지수는 비었고 평가 점수는 모든 행에 있다)."""
    return {"data": [{"name": f"Recent{i}", "slug": f"recent{i}", "evaluations": {
        "artificial_analysis_intelligence_index": 40.0 + i if i < indexed else None,
        "artificial_analysis_coding_index": None, "gpqa": 0.5 + i / 100}} for i in range(n)]}


async def test_an_answer_where_few_models_carry_the_index_still_replaces_the_cache(env, monkeypatch):
    """2026-11-04 의 AA 는 723행 중 97행에만 지능 지수를 냈다. 지수 비율로 거절하던 검사는 백그라운드 갱신도 사람이 누른 새로고침도 막아
    캐시를 멈춰 세웠다 — 평가 점수가 대부분의 행에 있으면 받는다."""
    monkeypatch.setenv("AA_API_KEY", "k")
    _seed_models(46)
    _age_cache(hours=25)
    monkeypatch.setattr(aa_bench, "_transport", _mock([], payload=_rescored(40, indexed=5)))
    res = await aa_bench.get_models()
    assert res["status"] == "ok" and res["source"] == "live" and len(res["models"]) == 40
    assert sum(m["intelligence_index"] is not None for m in res["models"]) == 5
    assert all(m["coding_index"] is None and m["evals"]["gpqa"] > 0 for m in res["models"])
    assert len(aa_bench.cache_doc()["models"]) == 40


async def test_an_answer_where_most_rows_carry_no_score_is_refused_even_on_a_manual_refresh(env, monkeypatch):
    monkeypatch.setenv("AA_API_KEY", "k")
    _seed_models(46)
    hollow = {"data": [{"name": f"Row{i}", "slug": f"row{i}",
                        "evaluations": {"artificial_analysis_intelligence_index": 30.0} if i < 10 else {}} for i in range(40)]}
    monkeypatch.setattr(aa_bench, "_transport", _mock([], payload=hollow))
    res = await aa_bench.get_models(refresh=True)
    assert res["status"] == "stale" and len(res["models"]) == 46 and "scored" in res["error"]


async def test_a_future_dated_cache_does_not_pin_the_ui_path_fresh(env, monkeypatch):
    monkeypatch.setenv("AA_API_KEY", "k")
    calls = []
    monkeypatch.setattr(aa_bench, "_transport", _mock(calls))
    await aa_bench.get_models()
    _age_cache(hours=-24)                                                # 시계가 튀어 하루 뒤로 찍혔다
    res = await aa_bench.get_models()
    assert res["source"] == "live" and len(calls) == 2


async def test_an_oversized_live_answer_and_an_endless_error_body_are_cut_short(env, monkeypatch):
    """화면 갱신 경로(async)도 본문을 다 메모리에 올리지 않는다 — 큰 응답은 상한에서, 오류 본문은 머리만 읽는다."""
    monkeypatch.setenv("AA_API_KEY", "k")
    consumed: list = []

    def endless_transport(status):
        async def chunks():
            while True:
                consumed.append(1)
                yield b"e" * 100
        return httpx.MockTransport(lambda request: httpx.Response(status, content=chunks()))

    monkeypatch.setattr(aa_bench, "MAX_BODY_BYTES", 250)
    monkeypatch.setattr(aa_bench, "_transport", endless_transport(200))
    res = await aa_bench.get_models()
    assert res["status"] == "error" and "too large" in res["error"] and len(consumed) < 10
    consumed.clear()
    monkeypatch.setattr(aa_bench, "_transport", endless_transport(500))
    res = await aa_bench.get_models()
    assert res["status"] == "error" and res["error"].startswith("AA api 500: ") and len(res["error"]) < 260 and len(consumed) < 10


async def test_a_write_failure_after_a_good_answer_still_returns_a_dict(env, monkeypatch):
    """받은 값을 못 쓰는 것(디스크·직렬화)이 화면 갱신 경로를 예외로 끝내지 않는다 — 캐시가 있으면 그것으로, 없으면 오류로 답한다."""
    monkeypatch.setenv("AA_API_KEY", "k")
    monkeypatch.setattr(aa_bench, "_transport", _mock([]))
    first = await aa_bench.get_models()                                          # 정상 저장으로 캐시를 만든다
    _age_cache(hours=25)
    for exc in (OSError("disk full"), UnicodeEncodeError("utf-8", "\ud83d", 0, 1, "surrogates not allowed")):
        def unwritable(models, exc=exc):
            raise exc
        monkeypatch.setattr(aa_bench, "_save_cache", unwritable)
        res = await aa_bench.get_models()
        assert res["status"] == "stale" and res["models"] == first["models"] and res["error"]
    aa_bench.cache_path().unlink()
    res = await aa_bench.get_models()
    assert res["status"] == "error" and res["models"] == [] and res["error"]
