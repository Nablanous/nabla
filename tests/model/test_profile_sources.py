"""OR2 벤치마크·모델 메타데이터 출처 레지스트리와 수신기 시험(R4 · D174 · PRD §3.5)."""
from __future__ import annotations
from _optional import needs_seed_roster

import asyncio
import json
import urllib.error

import pytest

from backend import agent_profiles, model_tasks as pr, profile_sources as ps, storage


def _synthetic_rows(source_id: str, count: int = 3) -> list[dict]:
    """합성 픽스처 행 — 실제 벤치마크 숫자를 싣지 않는다(Plan §1)."""
    rows = []
    for i in range(count):
        slug = f"synth-model-{i + 1}"
        name = f"Synth Model {i + 1}"
        if source_id == "openrouter":
            rows.append({
                "id": f"maker/{slug}",
                "name": f"Maker: {name}",
                "context_length": 128000 + i * 32000,
                "pricing": {
                    "prompt": "0.000002",
                    "completion": "0.000008",
                },
            })
        elif source_id == "epoch":
            rows.append({
                "id": slug,
                "name": name,
                "organization": "SynthOrg",
                "release_date": "2026-01-15",
                "scores": {
                    "gpqa_diamond": 0.70 + i * 0.05,
                    "math_500": 0.80 + i * 0.04,
                    "swe_bench_verified": 0.60 + i * 0.05,
                },
            })
        elif source_id == "arena":
            rows.append({
                "slug": slug,
                "name": name,
                "organization": "SynthOrg",
                "elo": 1200.0 + i * 25.0,
                "coding_elo": 1190.0 + i * 30.0,
                "math_elo": 1180.0 + i * 20.0,
                "votes": 5000 + i * 1000,
            })
        else:  # aa
            rows.append({
                "id": slug,
                "name": name,
                "slug": slug,
                "model_creators": {"name": "SynthOrg", "slug": "synthorg"},
                "evaluations": {
                    "artificial_analysis_intelligence_index": 60.0 + i * 5.0,
                    "artificial_analysis_coding_index": 58.0 + i * 5.0,
                    "artificial_analysis_math_index": 62.0 + i * 5.0,
                    "gpqa": 0.72,
                },
                " pricing": {},
                "median_output_tokens_per_second": 80.0 + i * 10.0,
                "median_time_to_first_token_seconds": 0.6,
                "pricing": {
                    "price_1m_input_tokens": 2.0,
                    "price_1m_output_tokens": 8.0,
                    "price_1m_blended_3_to_1": 3.5,
                },
            })
    return rows


def test_sources_registry_schema_and_permission_flags():
    assert set(ps.SOURCES) == {"aa", "openrouter", "epoch", "arena"}
    required_keys = {
        "id",
        "url",
        "cadence",
        "terms",
        "attribution",
        "raw_redistribution",
        "derived_output",
        "selection_guidance",
    }
    for sid, meta in ps.SOURCES.items():
        assert required_keys <= set(meta), f"{sid} missing keys"
        assert meta["id"] == sid
        assert isinstance(meta["url"], str) and meta["url"].startswith("https://")
        assert int(meta["cadence"]) > 0
        assert isinstance(meta["terms"], str) and meta["terms"].strip()
        assert isinstance(meta["attribution"], str) and meta["attribution"].strip()

    # AA 는 세 허락 플래그 모두 거짓(데이터 약관 v1.1 — 1.4, 1.10, 2.4(c), 2.5)
    assert ps.SOURCES["aa"]["raw_redistribution"] is False
    assert ps.SOURCES["aa"]["derived_output"] is False
    assert ps.SOURCES["aa"]["selection_guidance"] is False
    assert ps.is_agent_permitted("aa") is False
    assert ps.is_selection_guidance_permitted("aa", audience="agent", installed_build=False) is False
    assert ps.is_selection_guidance_permitted("aa", audience="owner", installed_build=True) is False
    assert ps.is_selection_guidance_permitted("aa", audience="owner", installed_build=False) is True

    # OpenRouter 는 가격·문맥 길이 재배포만 참, 선택 안내는 거짓
    assert ps.SOURCES["openrouter"]["raw_redistribution"] is True
    assert ps.SOURCES["openrouter"]["derived_output"] is True
    assert ps.SOURCES["openrouter"]["selection_guidance"] is False
    assert ps.is_agent_permitted("openrouter") is False
    assert ps.is_selection_guidance_permitted("openrouter", audience="owner", installed_build=False) is False
    assert ps.is_selection_guidance_permitted("openrouter", audience="agent", installed_build=False) is False

    # Epoch AI · Arena CC BY 4.0 공개 데이터셋은 셋 모두 참
    for sid in ("epoch", "arena"):
        assert ps.SOURCES[sid]["raw_redistribution"] is True
        assert ps.SOURCES[sid]["derived_output"] is True
        assert ps.SOURCES[sid]["selection_guidance"] is True
        assert ps.is_agent_permitted(sid) is True
        assert ps.is_selection_guidance_permitted(sid, audience="agent", installed_build=True) is True
        assert ps.is_selection_guidance_permitted(sid, audience="owner", installed_build=True) is True


def test_closed_status_vocabulary_and_future_clock_skew():
    assert ps.STATUS_VALUES == ("fresh", "stale", "failed", "unknown")
    now = 1_760_000_000.0

    # 1. 한 번도 받지 않음 -> unknown
    assert ps.classify_status(None, now=now, has_data=False, failed=False) == "unknown"

    # 2. 받기 실패 + 좋은 캐시 없음 -> failed
    assert ps.classify_status(None, now=now, has_data=False, failed=True) == "failed"

    # 3. 문턱 안 정상 캐시 -> fresh
    assert ps.classify_status(now - 3600, now=now, cadence=86_400, has_data=True, failed=False) == "fresh"

    # 4. 문턱 지남 -> stale (마지막 좋은 캐시 유지)
    assert ps.classify_status(now - 90_000, now=now, cadence=86_400, has_data=True, failed=False) == "stale"

    # 5. 좋은 캐시가 있으나 최근 갱신이 실패함 -> stale
    assert ps.classify_status(now - 600, now=now, cadence=86_400, has_data=True, failed=True) == "stale"

    # 6. 미래로 튄 fetched_at (> CLOCK_SKEW 300s) -> 언제나 unknown
    future_ts = now + ps.CLOCK_SKEW + 15.0
    assert ps.classify_status(future_ts, now=now, cadence=86_400, has_data=True, failed=False) == "unknown"
    assert ps.ts_to_iso(future_ts, now=now) is None

    # 캐시 파일에 미래 시각이 적혀 있어도 source_status 가 닫힌 어휘 안의 unknown 을 돌려준다
    rows = [ps.normalize_epoch_row(r) for r in _synthetic_rows("epoch", 3)]
    ps.write_cache("epoch", [r for r in rows if r], fetched_at=future_ts)
    st = ps.source_status("epoch", now=now)
    assert st["state"] in ps.STATUS_VALUES
    assert st["state"] == "unknown"
    assert st["fetched_at"] is None
    assert st["as_of"] is None
    assert st["age_seconds"] is None


def test_per_source_per_field_empty_and_zero_rules():
    # AA: 속도·지연·가격·문맥 길이 0.0 은 미측정(None), 점수 0.0 은 유효한 값(0.0)
    aa_row = ps.normalize_aa_row({
        "id": "synth-zero",
        "name": "Synth Zero",
        "slug": "synth-zero",
        "evaluations": {
            "artificial_analysis_intelligence_index": 0,
            "artificial_analysis_coding_index": 0.0,
            "artificial_analysis_math_index": "0.0",
            "gpqa": 0.0,
            "hle": 0,
        },
        "median_output_tokens_per_second": 0.0,
        "median_time_to_first_token_seconds": 0.0,
        "median_time_to_first_answer_token": 0.0,
        "pricing": {
            "price_1m_input_tokens": 0.0,
            "price_1m_output_tokens": 0.0,
            "price_1m_blended_3_to_1": 0.0,
        },
        "context_window_tokens": 0,
    })
    assert aa_row is not None
    assert aa_row["intelligence_index"] == 0.0
    assert aa_row["coding_index"] == 0.0
    assert aa_row["math_index"] == 0.0
    assert aa_row["evals"]["gpqa"] == 0.0
    assert aa_row["evals"]["hle"] == 0.0
    assert aa_row["output_tps"] is None
    assert aa_row["ttft_s"] is None
    assert aa_row["ttfat_s"] is None
    assert aa_row["price_in"] is None
    assert aa_row["price_out"] is None
    assert aa_row["price_blended"] is None
    assert aa_row["context_window_tokens"] is None

    # OpenRouter: 단가 0.0 · 문맥 길이 0 은 None, 정상 토큰당 단가는 1M 토큰당 USD 로 변환
    or_zero = ps.normalize_openrouter_row({
        "id": "maker/free-synth:free",
        "name": "Maker: Free Synth",
        "context_length": 0,
        "pricing": {"prompt": "0", "completion": "0.0"},
    })
    assert or_zero is not None
    assert or_zero["slug"] == "free-synth"
    assert or_zero["price_in"] is None
    assert or_zero["price_out"] is None
    assert or_zero["price_blended"] is None
    assert or_zero["context_window_tokens"] is None

    or_paid = ps.normalize_openrouter_row({
        "id": "anthropic/claude-sonnet-4-6",
        "name": "Anthropic: Claude Sonnet 4.6",
        "context_length": 200000,
        "pricing": {"prompt": "0.000003", "completion": "0.000015"},
    })
    assert or_paid is not None
    assert or_paid["creator"] == "anthropic"
    assert or_paid["slug"] == "claude-sonnet-4-6"
    assert or_paid["price_in"] == 3.0
    assert or_paid["price_out"] == 15.0
    assert or_paid["price_blended"] == 6.0
    assert or_paid["context_window_tokens"] == 200000

    # Epoch / Arena: 점수 0.0 은 값으로 보존되고 음수는 None
    ep_row = ps.normalize_epoch_row({
        "slug": "epoch-zero",
        "name": "Epoch Zero",
        "intelligence_index": 0.0,
        "coding_index": 0,
        "scores": {"gpqa": 0.0, "invalid_neg": -5.0},
    })
    assert ep_row is not None
    assert ep_row["intelligence_index"] == 0.0
    assert ep_row["coding_index"] == 0.0
    assert ep_row["evals"]["gpqa"] == 0.0
    assert "invalid_neg" not in ep_row["evals"]

    ar_row = ps.normalize_arena_row({
        "slug": "arena-zero",
        "name": "Arena Zero",
        "elo": 0.0,
        "coding_elo": 0,
        "votes": 0,
    })
    assert ar_row is not None
    assert ar_row["arena_score"] == 0.0
    assert ar_row["coding_index"] == 0.0
    assert ar_row["votes"] == 0


def test_receivers_atomic_write_and_preserve_cache_on_errors():
    now = 1_760_000_000.0
    payloads = {
        "openrouter": json.dumps({"data": _synthetic_rows("openrouter", 4)}),
        "epoch": json.dumps({"models": _synthetic_rows("epoch", 4)}),
        "arena": json.dumps({"leaderboard": _synthetic_rows("arena", 4)}),
        "aa": {"data": _synthetic_rows("aa", 4)},
    }

    for sid, raw in payloads.items():
        res = ps.refresh_source(sid, force=True, fetcher=lambda s, r=raw: r, now=now)
        assert res["refreshed"] is True
        assert res["state"] == "fresh"
        assert len(res["models"]) == 4
        assert ps.cache_path(sid).exists()

    # Epoch CSV 롱 포맷 파싱 확인
    csv_text = (
        "Model,Organization,Benchmark,Score,Publication date\n"
        "claude-sonnet-4-6,Anthropic,gpqa_diamond,0.78,2026-01-10\n"
        "claude-sonnet-4-6,Anthropic,swe_bench_verified,0.71,2026-01-10\n"
        "gpt-5-4,OpenAI,gpqa_diamond,0.81,2026-02-01\n"
    )
    csv_rows = ps.parse_payload("epoch", csv_text)
    assert len(csv_rows) == 2
    by_slug = {r["slug"]: r for r in csv_rows}
    assert by_slug["claude-sonnet-4-6"]["evals"]["gpqa"] == 0.78
    assert by_slug["claude-sonnet-4-6"]["coding_index"] == 0.71

    # 기존 캐시가 없을 때 네트워크 오류가 나면 state == "failed"
    ps.cache_path("arena").unlink()
    ps.clear_runtime_state()

    def _raise_timeout(_sid: str):
        raise urllib.error.URLError("timed out")

    failed_res = ps.refresh_source("arena", force=True, fetcher=_raise_timeout, now=now + 10)
    assert failed_res["refreshed"] is False
    assert failed_res["state"] == "failed"
    assert failed_res["models"] == []
    assert not ps.cache_path("arena").exists()


def test_implausible_payloads_never_overwrite_good_cache():
    now = 1_760_000_000.0
    good_rows = _synthetic_rows("epoch", 6)
    res = ps.refresh_source("epoch", force=True, fetcher=lambda _: {"models": good_rows}, now=now)
    assert res["refreshed"] is True
    assert len(res["models"]) == 6
    saved_before = json.loads(ps.cache_path("epoch").read_text(encoding="utf-8"))

    bad_payloads = [
        # 1. 빈 목록
        {"models": []},
        # 2. 최소 개수 미만(1건)
        {"models": good_rows[:1]},
        # 3. 기존 6건 대비 급격히 줄어든 응답(6 // 3 = 2 미만이거나 9건 대비 2건)
        "not-valid-json{{{",
        # 4. 모든 지표가 null 인 응답
        {"models": [{"slug": f"null-m-{i}", "name": f"Null {i}"} for i in range(6)]},
        # 5. HTML 리더보드 페이지 응답 거절
        "<!DOCTYPE html><html><body><table><tr><td>Model</td></tr></table></body></html>",
    ]

    for bad in bad_payloads:
        out = ps.refresh_source("epoch", force=True, fetcher=lambda _, b=bad: b, now=now + 30)
        assert out["refreshed"] is False
        assert len(out["models"]) == 6
        on_disk = json.loads(ps.cache_path("epoch").read_text(encoding="utf-8"))
        assert on_disk["models"] == saved_before["models"]
        assert on_disk["fetched_at"] == saved_before["fetched_at"]

    # 기존 9건 캐시가 있을 때 2건(< 9 // 3 = 3) 조각 응답 거절 확인
    nine_rows = _synthetic_rows("arena", 9)
    ps.refresh_source("arena", force=True, fetcher=lambda _: {"leaderboard": nine_rows}, now=now)
    trunc = ps.refresh_source(
        "arena",
        force=True,
        fetcher=lambda _: {"leaderboard": nine_rows[:2]},
        now=now + 20,
    )
    assert trunc["refreshed"] is False
    assert len(ps.load_cache("arena")["models"]) == 9


def test_submodel_matching_d142_and_benchmark_aliases():
    rows = [
        {"slug": "claude-sonnet-4-6", "name": "Claude Sonnet 4.6", "intelligence_index": 72.0},
        {"slug": "claude-sonnet-4-6-20250929", "name": "Claude Sonnet 4.6 (2025-09-29)", "intelligence_index": 68.0},
        {"slug": "claude-sonnet-4-5-20250929", "name": "Claude Sonnet 4.5 (2025-09-29)", "intelligence_index": 64.0},
        {"slug": "mystery-alpha-20250101", "name": "Mystery Alpha Jan", "intelligence_index": 50.0},
        {"slug": "mystery-alpha-20250601", "name": "Mystery Alpha Jun", "intelligence_index": 52.0},
        {"slug": "custom-vendor-target", "name": "Custom Vendor Target", "intelligence_index": 77.0},
    ]

    # 1. 평문 슬러그와 날짜 슬러그가 함께 있으면 평문 슬러그(현재 빌드)가 이긴다(D142)
    m_exact = ps.match_submodel("claude-sonnet-4-6", rows, aliases={})
    assert m_exact["matched"] is True
    assert m_exact["status"] == "exact"
    assert m_exact["row"]["slug"] == "claude-sonnet-4-6"

    # 2. 평문 슬러그가 없고 단일 날짜 슬러그만 있으면 dated 로 매칭된다
    m_dated = ps.match_submodel("claude-sonnet-4-5", rows, aliases={})
    assert m_dated["matched"] is True
    assert m_dated["status"] == "dated"
    assert m_dated["row"]["slug"] == "claude-sonnet-4-5-20250929"

    # 3. 평문 슬러그 없이 서로 다른 날짜 슬러그 여러 개가 걸리면 ambiguous 로 거절한다
    m_ambig = ps.match_submodel("mystery-alpha", rows, aliases={})
    assert m_ambig["matched"] is False
    assert m_ambig["status"] == "ambiguous"
    assert m_ambig["row"] is None

    # 4. 별칭 표(`benchmark_aliases.json`)에 등록된 이름은 별칭으로 정확히 매칭한다
    aliases = {pr._norm("my-special-submodel"): "custom-vendor-target"}
    m_alias = ps.match_submodel("my-special-submodel", rows, aliases=aliases)
    assert m_alias["matched"] is True
    assert m_alias["status"] == "alias"
    assert m_alias["row"]["slug"] == "custom-vendor-target"

    # 5. 별칭 대상이 출처 행에 없으면 이름 규칙으로 조용히 폴백하지 않고 broken_alias 를 낸다
    broken_aliases = {pr._norm("claude-sonnet-4-6"): "nonexistent-slug-999"}
    m_broken = ps.match_submodel("claude-sonnet-4-6", rows, aliases=broken_aliases)
    assert m_broken["matched"] is False
    assert m_broken["status"] == "broken_alias"
    assert m_broken["alias_missing"] == "nonexistent-slug-999"


@needs_seed_roster
def test_refresh_makes_zero_llm_adapter_calls_and_respects_daily_setting(monkeypatch, tmp_path):
    from backend.executor import adapters

    adapter_calls: list[str] = []

    def _forbid_adapter(*args, **kwargs):
        adapter_calls.append(repr((args, kwargs)))
        raise AssertionError("profile_sources must never invoke LLM adapters")

    monkeypatch.setattr(adapters, "build_adapter", _forbid_adapter)

    now = 1_760_000_000.0
    res = ps.refresh_all(
        force=True,
        include_models=False,
        fetcher=lambda sid: {"data": _synthetic_rows(sid, 3)},
        now=now,
    )
    assert set(res["sources"]) == {"aa", "openrouter", "epoch", "arena"}
    assert adapter_calls == []

    # 콜드 snapshot_data / build 는 외부 네트워크 수신기를 전혀 부르지 않는다
    fetch_calls: list[str] = []
    monkeypatch.setattr(ps, "_default_http_get", lambda url, **kw: fetch_calls.append(url) or "")
    snap = agent_profiles.snapshot_data()
    prof = agent_profiles.build("codex", snapshot=snap)
    assert prof["agent_id"] == "codex"
    assert fetch_calls == []

    # refresh_sources_daily = False 이면 auto_refresh_loop 가 refresh_all_async 를 부르지 않는다
    reg_dir = tmp_path / "registry"
    reg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(storage, "registry_dir", lambda: reg_dir)
    storage.save_app_settings({"refresh_sources_daily": False})
    assert storage.sources_refresh_choice() is False

    loop_calls: list[bool] = []

    async def _fake_refresh_all_async(**kwargs):
        loop_calls.append(True)
        return {}

    async def _stop_sleep(_seconds: float):
        raise asyncio.CancelledError()

    monkeypatch.setattr(ps, "refresh_all_async", _fake_refresh_all_async)
    monkeypatch.setattr(asyncio, "sleep", _stop_sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(ps.auto_refresh_loop())
    assert loop_calls == []

    # refresh_sources_daily = True 이면 한 번 갱신 후 다음 주기 대기에서 멈춘다
    storage.save_app_settings({"refresh_sources_daily": True})
    assert storage.sources_refresh_choice() is True
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(ps.auto_refresh_loop())
    assert len(loop_calls) == 1


def test_settings_api_validates_and_saves_refresh_sources_daily(monkeypatch, tmp_path):
    from httpx import ASGITransport, AsyncClient
    from backend.main import create_app

    reg_dir = tmp_path / "registry"
    reg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(storage, "registry_dir", lambda: reg_dir)

    async def _exercise():
        async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
            bad = await client.put("/api/settings", json={"refresh_sources_daily": "false"})
            assert bad.status_code == 400
            assert bad.json()["detail"] == "refresh_sources_daily must be true or false"

            off = await client.put("/api/settings", json={"refresh_sources_daily": False})
            assert off.status_code == 200
            assert off.json()["refresh_sources_daily"] is False
            got = await client.get("/api/settings")
            assert got.status_code == 200 and got.json()["refresh_sources_daily"] is False

            on = await client.put("/api/settings", json={"refresh_sources_daily": True})
            assert on.status_code == 200 and on.json()["refresh_sources_daily"] is True

    asyncio.run(_exercise())


def test_epoch_zip_archive_and_arena_hf_rows_schema():
    """Epoch `benchmark_data.zip` 아카이브와 Arena HuggingFace `rows[].row` 응답 스키마를 파싱한다."""
    import io
    import zipfile

    assert ps.SOURCES["epoch"]["url"] == "https://epoch.ai/data/benchmark_data.zip"
    assert "datasets-server.huggingface.co/rows" in ps.SOURCES["arena"]["url"]
    assert "lmarena-ai/leaderboard-dataset" in ps.SOURCES["arena"]["url"]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "epoch_capabilities_index/eci_scores.csv",
            "Model version,Model name,Organization,Release date,ECI Score\n"
            "claude-opus-4-6,Claude Opus 4.6,Anthropic,2026-05-01,152.4\n"
            "gpt-5-4-2026-04-01,GPT-5.4,OpenAI,2026-04-01,150.8\n",
        )
        zf.writestr(
            "swe_bench_verified.csv",
            "Model version,Organization,Release date,mean_score\n"
            "claude-opus-4-6,Anthropic,2026-05-01,0.742\n"
            "gpt-5-4-2026-04-01,OpenAI,2026-04-01,0.765\n",
        )
        zf.writestr(
            "gpqa_diamond.csv",
            "Model version,Organization,Best score (across scorers)\n"
            "claude-opus-4-6,Anthropic,0.812\n",
        )
        zf.writestr(
            "math_level_5.csv",
            "Model version,Organization,mean_score\n"
            "gpt-5-4-2026-04-01,OpenAI,0.925\n",
        )
    zip_bytes = buf.getvalue()
    assert zip_bytes.startswith(b"PK\x03\x04")

    epoch_rows = ps.parse_payload("epoch", zip_bytes)
    by_slug = {r["slug"]: r for r in epoch_rows}
    assert "claude-opus-4-6" in by_slug
    assert by_slug["claude-opus-4-6"]["evals"]["eci"] == pytest.approx(152.4)
    assert by_slug["claude-opus-4-6"]["evals"]["swe_bench"] == pytest.approx(0.742)
    assert by_slug["claude-opus-4-6"]["coding_index"] == pytest.approx(0.742)
    assert by_slug["claude-opus-4-6"]["evals"]["gpqa"] == pytest.approx(0.812)
    assert "gpt-5-4-2026-04-01" in by_slug
    assert by_slug["gpt-5-4-2026-04-01"]["evals"]["swe_bench"] == pytest.approx(0.765)
    assert by_slug["gpt-5-4-2026-04-01"]["coding_index"] == pytest.approx(0.765)
    assert by_slug["gpt-5-4-2026-04-01"]["evals"]["math_500"] == pytest.approx(0.925)
    assert by_slug["gpt-5-4-2026-04-01"]["math_index"] == pytest.approx(92.5)

    arena_hf_payload = {
        "features": [{"name": "model_name"}, {"name": "rating"}, {"name": "vote_count"}],
        "rows": [
            {
                "row_idx": 0,
                "row": {
                    "model_name": "claude-opus-4-6-thinking",
                    "organization": "Anthropic",
                    "rating": 1392.4,
                    "vote_count": 18420,
                    "category": "overall",
                    "leaderboard_publish_date": "2026-10-01",
                },
                "truncated_cells": [],
            },
            {
                "row_idx": 1,
                "row": {
                    "model_name": "gpt-5-4-high",
                    "organization": "OpenAI",
                    "rating": 1388.1,
                    "vote_count": 15200,
                    "category": "coding",
                    "leaderboard_publish_date": "2026-10-01",
                },
                "truncated_cells": [],
            },
        ],
    }
    arena_rows = ps.parse_payload("arena", arena_hf_payload)
    arena_by_slug = {r["slug"]: r for r in arena_rows}
    assert arena_by_slug["claude-opus-4-6"]["arena_score"] == pytest.approx(1392.4)
    assert arena_by_slug["claude-opus-4-6"]["evals"]["arena_elo"] == pytest.approx(1392.4)
    assert arena_by_slug["claude-opus-4-6"]["votes"] == 18420
    assert arena_by_slug["claude-opus-4-6"]["creator"] == "Anthropic"
    assert arena_by_slug["gpt-5-4"]["arena_score"] == pytest.approx(1388.1)
    assert arena_by_slug["gpt-5-4"]["evals"]["arena_elo"] == pytest.approx(1388.1)


def test_default_fetch_url_aa_calls_aa_bench_fetch_live_sync(monkeypatch):
    """`_default_fetch_url('aa')` 및 `refresh_all(fetcher=None)` 은 `AA_API_KEY` 확인 후 `aa_bench._fetch_live_sync()` 를 호출한다."""
    from backend import aa_bench

    monkeypatch.setattr(aa_bench, "load_env", lambda: None)
    monkeypatch.delenv("AA_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="AA_API_KEY not configured"):
        ps._default_fetch_url("aa")

    # refresh_all(fetcher=None) 에서 AA_API_KEY 가 없을 때 AttributeError 없이 aa 를 건너뛰는지 검증
    def _fake_http_get(url: str, *, timeout: float = 20.0):
        if "openrouter" in url:
            return json.dumps({"data": _synthetic_rows("openrouter", 3)})
        if "epoch" in url:
            return json.dumps({"models": _synthetic_rows("epoch", 3)})
        return json.dumps({"leaderboard": _synthetic_rows("arena", 3)})

    monkeypatch.setattr(ps, "_default_http_get", _fake_http_get)
    all_no_key = ps.refresh_all(force=True, include_models=False, fetcher=None, now=1_760_000_100.0)
    assert all_no_key["sources"]["openrouter"]["refreshed"] is True
    assert all_no_key["sources"]["epoch"]["refreshed"] is True
    assert all_no_key["sources"]["arena"]["refreshed"] is True
    assert all_no_key["sources"]["aa"].get("refreshed") is not True

    called = []
    monkeypatch.setenv("AA_API_KEY", "test-aa-key")
    monkeypatch.setattr(
        aa_bench,
        "_fetch_live_sync",
        lambda key=None: called.append(key) or _synthetic_rows("aa", 3),
    )
    rows = ps._default_fetch_url("aa")
    assert called == ["test-aa-key"]                    # 확인한 키를 그대로 싣는다 — 오류 문장을 걷을 때 그 키를 쥔다
    assert rows[0]["slug"] == "synth-model-1"

    all_with_key = ps.refresh_all(force=True, include_models=False, fetcher=None, now=1_760_000_200.0)
    assert all_with_key["sources"]["aa"]["refreshed"] is True
    assert len(called) == 2


def test_epoch_csv_row_with_eval_run_id_and_model_version_effort_matches_submodel():
    """Epoch 개별 CSV 행에 실행 `id` 와 `Model version` 이 함께 있을 때 `Model version` 기준으로 슬러그·변형을 정규화해 `match_submodel` 에 이어진다."""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "swe_bench_verified.csv",
            "id,Model version,Organization,Release date,mean_score\n"
            "eval-run-991,glm-5.2_max,Zhipu AI,2026-03-10,0.715\n"
            "eval-run-992,claude-opus-4-6_high,Anthropic,2026-05-01,0.742\n"
            "eval-run-993,gpt-5.4_unknown,OpenAI,2026-04-01,0.765\n",
        )
    epoch_rows = ps.parse_payload("epoch", buf.getvalue())
    by_slug = {r["slug"]: r for r in epoch_rows}
    assert "glm-5-2" in by_slug
    assert by_slug["glm-5-2"]["name"] == "glm-5.2 (max)"
    assert by_slug["glm-5-2"]["effort"] == "max"
    assert by_slug["glm-5-2"]["coding_index"] == pytest.approx(0.715)

    m_plain = ps.match_submodel("glm-5.2", epoch_rows, aliases={})
    assert m_plain["matched"] is True
    assert m_plain["family_key"] == "glm-5-2"
    assert m_plain["row"]["effort"] == "max"

    m_eff = ps.match_submodel("glm-5.2", epoch_rows, effort="max", aliases={})
    assert m_eff["matched"] is True
    assert m_eff["family_key"] == "glm-5-2"
    assert m_eff["row"]["coding_index"] == pytest.approx(0.715)

    m_unk = ps.match_submodel("gpt-5.4", epoch_rows, aliases={})
    assert m_unk["matched"] is True
    assert m_unk["family_key"] == "gpt-5-4"
    assert m_unk["row"]["name"] == "gpt-5.4"
