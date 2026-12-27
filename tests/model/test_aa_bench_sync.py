"""aa_bench 의 설계 도구용 동기 갱신 검증 — 신선도 창·쿨다운·캐시 서빙·경합·비밀 비노출, 그리고 못 잰 0.0 의 None 화.

네트워크는 `httpx.MockTransport` 를 `_sync_transport` 로 주입한다(tests/conftest.py 의 봉인이 실 전송을 막는다). 시각은 `now=` 로 고정한다.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend import aa_bench, filelock, storage

NOW = datetime(2026, 9, 29, 12, 0, tzinfo=timezone.utc)
SENTINEL_KEY = "sk-aa-SENTINEL-do-not-leak"


def _payload():
    return {"data": [
        {"name": "Alpha (high)", "slug": "alpha", "model_creator": {"name": "Lab"}, "release_date": "2026-09-01",
         "evaluations": {"artificial_analysis_intelligence_index": 50.0, "hle": 0.5},
         "pricing": {"price_1m_input_tokens": 2.0, "price_1m_output_tokens": 10.0, "price_1m_blended_3_to_1": 4.0},
         "median_output_tokens_per_second": 90.0, "median_time_to_first_token_seconds": 1.5},
        {"name": "Unmeasured", "slug": "unmeasured", "model_creator": {"name": "Lab"},
         "evaluations": {"artificial_analysis_intelligence_index": 20.0},
         "pricing": {"price_1m_input_tokens": 0, "price_1m_output_tokens": 0, "price_1m_blended_3_to_1": 0},
         "median_output_tokens_per_second": 0, "median_time_to_first_token_seconds": 0},
    ]}


@pytest.fixture
def env(tmp_path, monkeypatch, unsealed_aa_refresh):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setenv("AA_API_KEY", SENTINEL_KEY)
    monkeypatch.setattr(aa_bench, "load_env", lambda: None)
    monkeypatch.setattr(aa_bench, "_sync_transport", None)
    return tmp_path


def _seed(age_hours: float, models=None, *, now: datetime = NOW):
    """`now`(기본 NOW) 기준 age_hours 전에 받은 캐시를 심는다."""
    aa_bench.cache_path().parent.mkdir(parents=True, exist_ok=True)
    fetched = (now - timedelta(hours=age_hours)).isoformat()
    aa_bench.cache_path().write_text(json.dumps({"fetched_at": fetched, "models": [{"name": "Old", "slug": "old"}] if models is None else models}),
                                     encoding="utf-8")


def _mock(calls, *, status=200, exc=None, body=None):
    def handle(request):
        calls.append(request)
        if exc is not None:
            raise exc
        return httpx.Response(status, json=_payload() if body is None else body, content=None) if body != "bad" \
            else httpx.Response(status, content=b"<html>not json</html>")
    return httpx.MockTransport(handle)


def test_fresh_cache_is_served_without_a_request(env, monkeypatch):
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls))
    _seed(1.0)
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "fresh" and calls == [] and 3500 < got["age_s"] < 3700


def test_stale_cache_is_refreshed_once_then_fresh(env, monkeypatch):
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls))
    _seed(7.0)                                                          # DESIGN_MAX_AGE(6h) 를 넘겼다
    first = aa_bench.refresh_if_stale_sync(now=NOW)
    assert first["status"] == "refreshed" and len(calls) == 1
    assert calls[0].headers["x-api-key"] == SENTINEL_KEY
    cache = json.loads(aa_bench.cache_path().read_text(encoding="utf-8"))
    assert {m["name"] for m in cache["models"]} == {"Alpha (high)", "Unmeasured"}
    assert aa_bench.refresh_if_stale_sync(now=datetime.now(timezone.utc))["status"] == "fresh"   # 방금 받았다 — 다시 안 부른다
    assert len(calls) == 1


def test_unmeasured_zeros_become_none(env, monkeypatch):
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock([]))
    aa_bench.refresh_if_stale_sync(now=NOW)
    rows = {m["name"]: m for m in json.loads(aa_bench.cache_path().read_text(encoding="utf-8"))["models"]}
    assert rows["Alpha (high)"]["output_tps"] == 90.0 and rows["Alpha (high)"]["price_blended"] == 4.0
    for key in ("output_tps", "ttft_s", "price_in", "price_out", "price_blended"):
        assert rows["Unmeasured"][key] is None, key                     # 0 은 값이 아니라 모름이다


def test_old_cache_with_zeros_is_read_as_unknown(env):
    """이미 디스크에 있는 옛 캐시(0.0 이 그대로)도 읽는 자리에서 None 이 된다 — 화면이 $0.00 을 데이터로 그리지 않는다."""
    _seed(1.0, [{"name": "Legacy", "slug": "legacy", "output_tps": 0.0, "ttft_s": 0.0, "price_blended": 0.0,
                 "price_in": 0.0, "price_out": 0.0, "intelligence_index": 0.0, "evals": {"hle": 0.0}}])
    row = aa_bench._load_cache()["models"][0]
    assert row["output_tps"] is None and row["price_blended"] is None and row["ttft_s"] is None
    assert row["intelligence_index"] == 0.0 and row["evals"]["hle"] == 0.0     # 점수 0 은 값이다(진짜 0점일 수 있다)


def test_no_key_serves_the_cache_and_no_data_says_so(env, monkeypatch):
    monkeypatch.delenv("AA_API_KEY")
    assert aa_bench.refresh_if_stale_sync(now=NOW)["status"] == "no_data"
    _seed(30.0)
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "no_key" and got["fetched_at"]


@pytest.mark.parametrize("kwargs,kind", [
    ({"status": 500}, "http_500"),
    ({"status": 401}, "http_401"),
    ({"exc": httpx.ConnectError("boom https://artificialanalysis.ai secret")}, "network"),
    ({"exc": httpx.ReadTimeout("slow")}, "timeout"),
    ({"body": "bad"}, "bad_payload"),
])
def test_failures_serve_the_stale_cache_with_a_closed_error_kind(env, monkeypatch, kwargs, kind):
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls, **kwargs))
    _seed(8.0)
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "stale" and got["error_kind"] == kind and got["fetched_at"]
    text = json.dumps(got)
    for leak in (SENTINEL_KEY, "artificialanalysis", "boom", "secret", "html"):
        assert leak not in text                                          # 예외 문구·URL·키는 모델이 읽는 결과에 실리지 않는다


def test_failure_without_a_cache_is_an_error_not_a_crash(env, monkeypatch):
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock([], status=500))
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "error" and got["fetched_at"] is None


def test_cooldown_after_a_failure_then_retry(env, monkeypatch):
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls, status=500))
    _seed(8.0)
    assert aa_bench.refresh_if_stale_sync(now=NOW)["status"] == "stale" and len(calls) == 1
    soon = aa_bench.refresh_if_stale_sync(now=NOW + timedelta(minutes=5))
    assert soon["status"] == "cooldown" and soon["error_kind"] == "http_500" and len(calls) == 1   # AA 가 죽었을 때 호출마다 10초씩 잃지 않는다
    later = aa_bench.refresh_if_stale_sync(now=NOW + aa_bench_gap(1))
    assert later["status"] == "stale" and len(calls) == 2                # 쿨다운이 지나면 다시 시도한다


def aa_bench_gap(extra_minutes: int) -> timedelta:
    return timedelta(seconds=aa_bench.MIN_ATTEMPT_GAP) + timedelta(minutes=extra_minutes)


def test_concurrent_callers_fetch_exactly_once(env, monkeypatch):
    calls: list = []
    gate = threading.Barrier(4)
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls))
    now = datetime.now(timezone.utc)                                     # 받은 캐시의 fetched_at 은 실제 시계다 — 고정한 NOW 와 섞지 않는다
    _seed(9.0, now=now)
    results: list = []

    def worker():
        gate.wait()
        results.append(aa_bench.refresh_if_stale_sync(now=datetime.now(timezone.utc))["status"])       # 호출마다 자기 시계 — 받은 쪽보다 이른 쪽이 있다

    threads = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in threads]
    [t.join(timeout=30) for t in threads]
    assert len(calls) == 1                                               # 락 안에서 다시 읽어 중복 fetch 를 막는다
    assert sorted(results).count("refreshed") == 1 and set(results) <= {"refreshed", "fresh"}


def test_lock_held_elsewhere_degrades_to_busy(env, monkeypatch):
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls))
    monkeypatch.setattr(aa_bench, "LOCK_WAIT", 0.3)
    _seed(9.0)
    held, release = threading.Event(), threading.Event()

    def hold():                                                          # 다른 프로세스가 받는 중인 것과 같다(파일 락은 핸들 단위다)
        with filelock.exclusive(aa_bench._lock_path()):
            held.set()
            release.wait(10)

    t = threading.Thread(target=hold)
    t.start()
    assert held.wait(5)
    try:
        got = aa_bench.refresh_if_stale_sync(now=NOW)
    finally:
        release.set()
        t.join(5)
    assert got["status"] == "busy" and got["fetched_at"] and calls == []


def test_cache_status_reads_only(env):
    assert aa_bench.cache_status(NOW) == {"fetched_at": None, "age_s": None}
    _seed(2.0)
    got = aa_bench.cache_status(NOW)
    assert got["fetched_at"] and 7100 < got["age_s"] < 7300


# ── 못 믿을 응답 · 경계 · 경합 (2차 검토가 찾은 자리) ─────────────────────────────

def _rows(n):
    return [{"name": f"Old{i}", "slug": f"old{i}", "intelligence_index": 10.0 + i} for i in range(n)]


def _answer(n):
    return {"data": [{"name": f"New{i}", "slug": f"new{i}", "model_creator": {"name": "Lab"},
                      "evaluations": {"artificial_analysis_intelligence_index": 20.0 + i}} for i in range(n)]}


@pytest.mark.parametrize("body", [
    {"data": []}, [], {"data": [{"slug": "x"}]}, {"data": [{"name": ""}]},                       # 빈 목록·이름 없는 행
    {"data": [{"name": f"Hollow{i}", "slug": f"h{i}"} for i in range(400)]},                     # 껍데기(점수가 하나도 없다 — 스키마가 바뀌었다)
])
def test_a_well_formed_but_empty_or_hollow_answer_never_replaces_a_good_cache(env, monkeypatch, body):
    """HTTP 200 에 빈 목록이 오면 예외 없이 캐시가 0행이 되고 "방금 받음" 으로 6시간 서빙됐다 — stale-if-error 는 예외에만 듣는다."""
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls, body=body))
    _seed(8.0, _rows(46))
    before = aa_bench.cache_path().read_bytes()
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "stale" and got["error_kind"] == "bad_payload"
    assert aa_bench.cache_path().read_bytes() == before                                          # 좋은 캐시가 그대로다
    soon = aa_bench.refresh_if_stale_sync(now=NOW + timedelta(minutes=5))
    assert soon["status"] == "cooldown" and soon["error_kind"] == "bad_payload" and len(calls) == 1   # 쿨다운도 걸린다


def test_a_much_smaller_answer_is_refused_but_a_modest_shrink_and_a_small_cache_are_not(env, monkeypatch):
    monkeypatch.setattr(aa_bench, "MIN_ATTEMPT_GAP", 0)
    _seed(8.0, _rows(46))
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock([], body=_answer(20)))
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "stale" and got["error_kind"] == "bad_payload"                       # 46 → 20: 절반 미만(쪽 나눔·잘린 응답 같은 것)
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock([], body=_answer(30)))
    assert aa_bench.refresh_if_stale_sync(now=NOW)["status"] == "refreshed"                      # 46 → 30 은 정당한 축소다
    _seed(8.0, _rows(10))
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock([], body=_answer(1)))
    assert aa_bench.refresh_if_stale_sync(now=NOW)["status"] == "refreshed"                      # 작은 캐시는 비율을 안 따진다 — 못 헤어나는 일이 없다


def test_an_answer_where_few_models_carry_the_index_is_taken_by_the_design_tool_too(env, monkeypatch):
    """AA 가 지능 지수를 최근 모델 일부에만 내도(2026-11-04 실측 723행 중 97행) 평가 점수가 대부분의 행에 있으면 받는다 — 설계 도구의 갱신도 멈추지 않는다."""
    _seed(8.0, _rows(46))
    body = {"data": [{"name": f"Recent{i}", "slug": f"recent{i}", "evaluations": {
        "artificial_analysis_intelligence_index": 40.0 + i if i < 5 else None, "hle": 0.2 + i / 100}} for i in range(40)]}
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock([], body=body))
    assert aa_bench.refresh_if_stale_sync(now=NOW)["status"] == "refreshed"
    rows = aa_bench.cache_doc()["models"]
    assert len(rows) == 40 and sum(m["intelligence_index"] is not None for m in rows) == 5


def test_a_cold_start_with_an_empty_answer_is_an_error_and_writes_nothing(env, monkeypatch):
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock([], body={"data": []}))
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "error" and got["error_kind"] == "bad_payload" and got["fetched_at"] is None
    assert not aa_bench.cache_path().exists()


def test_a_cache_file_with_no_models_counts_as_no_cache(env, monkeypatch):
    """옛 갱신이 빈 응답으로 덮어 둔 파일 — 방금 받은 것처럼 보여도 서빙하지 않고 바로 다시 받는다."""
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls))
    _seed(0.1, [])
    assert aa_bench.cache_doc() is None and aa_bench.cache_status(NOW) == {"fetched_at": None, "age_s": None}
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "refreshed" and len(calls) == 1


def test_the_failure_cooldown_is_rechecked_under_the_lock(env, monkeypatch):
    """줄 선 여섯이 앞선 쪽의 실패를 못 보고 AA 를 여섯 번 두드리던 것(429 일 때는 한도까지 깎는다)."""
    calls: list = []
    gate = threading.Barrier(6)
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls, status=500))
    monkeypatch.setattr(aa_bench, "LOCK_WAIT", 10.0)                     # 줄 선 쪽이 busy 로 빠지지 않고 표식을 볼 때까지 기다린다
    now = datetime.now(timezone.utc)
    _seed(9.0, now=now)
    results: list = []

    def worker():
        gate.wait()
        results.append(aa_bench.refresh_if_stale_sync(now=datetime.now(timezone.utc))["status"])       # 호출마다 자기 시계 — 표식을 쓴 쪽보다 이른 쪽이 있다

    threads = [threading.Thread(target=worker) for _ in range(6)]
    [t.start() for t in threads]
    [t.join(timeout=30) for t in threads]
    assert len(calls) == 1
    assert sorted(results).count("stale") == 1 and set(results) <= {"stale", "cooldown"}


def test_a_marker_kind_outside_the_closed_vocabulary_is_never_echoed(env, monkeypatch):
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock([]))
    _seed(8.0)
    marker = aa_bench._attempt_path()
    for kind in ({"path": "C:/secret", "key": SENTINEL_KEY}, "x" * 5000, "http_500", None):
        marker.write_text(json.dumps({"at": NOW.isoformat(), "ok": False, "kind": kind}), encoding="utf-8")
        got = aa_bench.refresh_if_stale_sync(now=NOW + timedelta(minutes=1))
        assert got["status"] == "cooldown" and got["error_kind"] == ("http_500" if kind == "http_500" else "error")
        assert SENTINEL_KEY not in json.dumps(got) and len(json.dumps(got)) < 300
    marker.write_text(json.dumps({"at": (NOW + timedelta(days=1)).isoformat(), "ok": False, "kind": "http_500"}), encoding="utf-8")
    assert aa_bench.refresh_if_stale_sync(now=NOW)["status"] == "refreshed"      # 미래로 찍힌 표식은 쿨다운이 아니다


def test_error_kind_is_a_closed_vocabulary_for_every_exception():
    assert aa_bench._error_kind(RuntimeError("secret " + SENTINEL_KEY)) == "error" and aa_bench._error_kind(KeyError("x")) == "error"
    assert aa_bench._error_kind(OSError("disk")) == "io" and aa_bench._error_kind(ValueError("bad")) == "bad_payload"
    assert aa_bench._error_kind(aa_bench._AAStatusError(429)) == "http_429"
    assert aa_bench._error_kind(httpx.ReadTimeout("t")) == "timeout" and aa_bench._error_kind(httpx.ConnectError("c")) == "network"


def test_a_lock_file_that_cannot_be_opened_degrades_to_the_cache(env, monkeypatch):
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls))
    _seed(9.0)
    aa_bench._lock_path().mkdir()                                        # 잠금 파일 자리에 디렉터리 — 열 수 없다
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "stale" and got["error_kind"] == "io" and calls == []


def test_a_local_write_failure_is_not_aas_fault_and_starts_no_cooldown(env, monkeypatch):
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls))
    _seed(9.0)

    def disk_full(models):
        raise OSError("disk full")

    monkeypatch.setattr(aa_bench, "_save_cache", disk_full)
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "stale" and got["error_kind"] == "io"
    again = aa_bench.refresh_if_stale_sync(now=NOW + timedelta(seconds=5))
    assert again["status"] == "stale" and len(calls) == 2                # 쿨다운 없이 바로 다시 시도한다


def test_with_no_cache_to_fall_back_on_the_cooldown_is_short(env, monkeypatch):
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls, status=500))
    assert aa_bench.refresh_if_stale_sync(now=NOW)["status"] == "error"
    assert aa_bench.refresh_if_stale_sync(now=NOW + timedelta(seconds=30))["status"] == "cooldown" and len(calls) == 1
    assert aa_bench.refresh_if_stale_sync(now=NOW + timedelta(seconds=aa_bench.COLD_ATTEMPT_GAP + 1))["status"] == "error"
    assert len(calls) == 2                                               # 답할 자료가 없는데 30분씩 기다리게 하지 않는다


def test_a_future_dated_cache_is_not_fresh_but_clock_jitter_is(env, monkeypatch):
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls))
    _seed(-24.0)                                                         # 하루 뒤로 찍힌 fetched_at(시계가 튀었다) — 0 으로 자르면 실제 시각이 따라잡을 때까지 신선하다
    assert aa_bench.cache_status(NOW)["age_s"] is None
    assert aa_bench.refresh_if_stale_sync(now=NOW)["status"] == "refreshed" and len(calls) == 1
    _seed(-10 / 3600)                                                    # 10초 뒤 — 락을 기다리던 쪽의 시각이 받은 쪽보다 이른 정도다
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "fresh" and got["age_s"] == 0.0 and len(calls) == 1


def test_a_cache_exactly_max_age_old_is_stale(env, monkeypatch):
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls))
    _seed(aa_bench.DESIGN_MAX_AGE / 3600)                                # 경계: 정확히 6시간은 낡은 것이다
    assert aa_bench.refresh_if_stale_sync(now=NOW)["status"] == "refreshed" and len(calls) == 1


def test_a_slow_drip_answer_is_cut_by_the_total_deadline(env, monkeypatch):
    """timeout 은 동작마다 재서 한 바이트씩 흘리는 응답은 44초도 통과했다 — 락을 쥔 채 설계 턴을 잡지 못하게 총 상한이 자른다."""
    monkeypatch.setattr(aa_bench, "SYNC_DEADLINE", -1.0)                 # 첫 조각에서 이미 넘는다
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock([]))
    _seed(8.0)
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "stale" and got["error_kind"] == "timeout"


def test_strings_from_aa_are_cleaned_and_bounded():
    """이름·제작사·출시일은 모델이 읽는 도구 결과와 프롬프트에 실린다 — 제어문자·짝 없는 서로게이트를 지우고 길이를 자른다."""
    rows = aa_bench._normalize({"data": [
        {"name": "A" * 500 + "\x00", "slug": "s" * 500, "model_creator": {"name": "C" * 500}, "release_date": "2026-09-01" + "9" * 5000,
         "evaluations": {"artificial_analysis_intelligence_index": 1.0}},
        {"name": "\x00\x01", "slug": "gone"},                            # 지우고 나면 이름이 없다 — 행을 버린다
        {"name": "ok\ud83d name"}]})
    assert [len(rows[0][k]) for k in ("name", "slug", "creator", "release_date")] == [120, 120, 60, 32] and "\x00" not in rows[0]["name"]
    assert len(rows) == 2 and rows[1]["name"] == "ok name"


# ── 3차 검토가 찾은 자리 — 시계 오차·본문 크기·껍데기 비율·저장 실패의 종류
def _mixed(with_index, without):
    return {"data": [{"name": f"W{i}", "slug": f"w{i}", "evaluations": {"artificial_analysis_intelligence_index": 30.0 + i}} for i in range(with_index)]
                    + [{"name": f"N{i}", "slug": f"n{i}"} for i in range(without)]}


def test_a_marker_a_few_seconds_ahead_of_the_caller_still_cools_down(env, monkeypatch):
    """락을 기다린 쪽의 now 는 실패를 기록한 쪽의 now 보다 이를 수 있다 — 그 몇 초를 못 보면 앞선 쪽의 실패를 못 보고 AA 를 다시 두드린다."""
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls))
    _seed(8.0)
    marker = aa_bench._attempt_path()
    marker.write_text(json.dumps({"at": (NOW + timedelta(seconds=2)).isoformat(), "ok": False, "kind": "http_500"}), encoding="utf-8")
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "cooldown" and got["error_kind"] == "http_500" and calls == []
    marker.write_text(json.dumps({"at": (NOW + timedelta(seconds=aa_bench.CLOCK_SKEW + 1)).isoformat(), "ok": False, "kind": "http_500"}), encoding="utf-8")
    assert aa_bench.refresh_if_stale_sync(now=NOW)["status"] == "refreshed" and len(calls) == 1      # 시계가 튄 값은 여전히 무시한다


def test_an_oversized_answer_is_refused_before_it_is_read_whole(env, monkeypatch):
    consumed: list = []

    def endless():
        while True:
            consumed.append(1)
            yield b"x" * 100

    monkeypatch.setattr(aa_bench, "MAX_BODY_BYTES", 250)
    monkeypatch.setattr(aa_bench, "_sync_transport", httpx.MockTransport(lambda request: httpx.Response(200, content=endless())))
    _seed(8.0)
    before = aa_bench.cache_path().read_bytes()
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "stale" and got["error_kind"] == "bad_payload" and len(consumed) < 10      # 끝없는 본문을 끝까지 읽지 않는다
    assert aa_bench.cache_path().read_bytes() == before


def test_most_rows_must_carry_some_score(env, monkeypatch):
    """필드 이름이 바뀌어 점수가 한두 행에만 남은 응답을 하나라도 있다는 이유로 받으면 표가 껍데기가 된다 — 점수 있는 행이 절반 미만이면 못 믿는다.
    어느 점수인지는 묻지 않는다(지수가 일부 행에만 있고 평가 점수가 대부분의 행에 있는 응답은 받는다 — `test_an_answer_where_few_models_carry_the_index_*`)."""
    monkeypatch.setattr(aa_bench, "MIN_ATTEMPT_GAP", 0)
    _seed(8.0, _rows(10))
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock([], body=_mixed(4, 8)))                  # 4/12
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "stale" and got["error_kind"] == "bad_payload"
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock([], body=_mixed(6, 6)))                  # 정확히 절반은 받는다
    assert aa_bench.refresh_if_stale_sync(now=NOW)["status"] == "refreshed"


def test_a_payload_that_cannot_be_written_is_a_bad_payload_with_a_cooldown(env, monkeypatch):
    calls: list = []
    monkeypatch.setattr(aa_bench, "_sync_transport", _mock(calls))
    _seed(9.0)

    def unwritable(models):
        raise UnicodeEncodeError("utf-8", "\ud83d", 0, 1, "surrogates not allowed")

    monkeypatch.setattr(aa_bench, "_save_cache", unwritable)
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "stale" and got["error_kind"] == "bad_payload"                          # 도구 호출은 죽지 않는다
    again = aa_bench.refresh_if_stale_sync(now=NOW + timedelta(seconds=5))
    assert again["status"] == "cooldown" and len(calls) == 1                                        # 같은 응답은 다시 받아도 같다


def test_eval_keys_and_non_finite_numbers_from_aa_are_cleaned():
    rows = aa_bench._normalize({"data": [
        {"name": "A", "evaluations": {"good": 0.5, "ba\x00d": 0.3, "k" * 500: 0.2, "\ud83d": 0.1, "": 0.9, "artificial_analysis_intelligence_index": 5.0},
         "median_output_tokens_per_second": float("nan"), "median_time_to_first_token_seconds": float("inf"),
         "price_1m_input_tokens": 10 ** 400, "pricing": {"price_1m_output_tokens": 3.0}}]})
    row = rows[0]
    assert set(row["evals"]) == {"good", "bad", "k" * 60} and row["intelligence_index"] == 5.0        # 이름 없는 키·짝 없는 서로게이트 키는 버린다
    assert row["output_tps"] is None and row["ttft_s"] is None and row["price_in"] is None and row["price_out"] == 3.0
    json.dumps(rows, allow_nan=False)                                                               # NaN·Infinity 는 저장되지 않는다


def test_a_declared_size_over_the_cap_is_refused_without_reading_the_body(env, monkeypatch):
    consumed: list = []

    def body():
        consumed.append(1)
        yield b"x"

    monkeypatch.setattr(aa_bench, "MAX_BODY_BYTES", 1000)
    monkeypatch.setattr(aa_bench, "_sync_transport", httpx.MockTransport(
        lambda request: httpx.Response(200, content=body(), headers={"content-length": "999999999"})))
    _seed(8.0)
    got = aa_bench.refresh_if_stale_sync(now=NOW)
    assert got["status"] == "stale" and got["error_kind"] == "bad_payload" and consumed == []
