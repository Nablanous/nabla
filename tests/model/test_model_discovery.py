"""CLI 동적 모델 발견(D31) — codex 캐시/claude API 발견 + additive 병합 + effort 게이트."""
from __future__ import annotations

import asyncio
import copy
import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from backend import model_discovery, storage
from backend.executor.adapters.mock import MockAdapter
from backend.model_discovery import apply_discovery, discover_claude, discover_codex, with_new_models

from _paths import REPO_ROOT
from _models import load_models


REGISTRY = REPO_ROOT / "registry"


# ── 픽스처 데이터 — 2026-07-16 이 머신 실측 형식 축약판 ─────────────
def _lv(*efforts: str) -> list[dict]:
    return [{"effort": e} for e in efforts]


_CODEX_CACHE = {
    "fetched_at": "2026-07-15T16:48:48Z",
    "models": [
        # priority 뒤섞어 기록 — 정렬(오름차순) 검증
        {"slug": "gpt-5.5", "display_name": "GPT-5.5", "priority": 7, "visibility": "list",
         "supported_reasoning_levels": _lv("low", "medium", "high", "xhigh")},
        {"slug": "gpt-5.6-sol", "display_name": "GPT-5.6-Sol", "priority": 1,
         "visibility": "list", "default_reasoning_level": "low",
         "supported_reasoning_levels": _lv("low", "medium", "high", "xhigh", "max", "ultra")},
        {"slug": "codex-auto-review", "display_name": "Codex Auto Review", "priority": 43,
         "visibility": "hide",  # hide → 제외돼야 함
         "supported_reasoning_levels": _lv("low", "medium", "high", "xhigh")},
        {"slug": "gpt-5.6-terra", "display_name": "GPT-5.6-Terra", "priority": 2,
         "visibility": "list",
         "supported_reasoning_levels": _lv("low", "medium", "high", "xhigh", "max", "ultra")},
        {"slug": "gpt-5.3-codex-spark", "display_name": "GPT-5.3-Codex-Spark", "priority": 26,
         "visibility": "list",
         "supported_reasoning_levels": _lv("low", "medium", "high", "xhigh")},
        {"slug": "gpt-5.6-luna", "display_name": "GPT-5.6-Luna", "priority": 3,
         "visibility": "list",
         "supported_reasoning_levels": _lv("low", "medium", "high", "xhigh", "max")},
        {"slug": "gpt-5.4", "display_name": "GPT-5.4", "priority": 16, "visibility": "list",
         "supported_reasoning_levels": _lv("low", "medium", "high", "xhigh")},
        {"slug": "gpt-5.4-mini", "display_name": "GPT-5.4-mini", "priority": 23,
         "visibility": "list",
         "supported_reasoning_levels": _lv("low", "medium", "high", "xhigh")},
    ],
}

_CODEX_ORDER = ["gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna", "gpt-5.5",
                "gpt-5.4", "gpt-5.4-mini", "gpt-5.3-codex-spark"]

# claude GET /v1/models 실측(2026-07-16) 10개 중 5개 샘플 — haiku 날짜접미사 포함
_CLAUDE_API_5 = [
    {"id": "claude-sonnet-5", "display_name": "Claude Sonnet 5"},
    {"id": "claude-fable-5", "display_name": "Claude Fable 5"},
    {"id": "claude-opus-4-7", "display_name": "Claude Opus 4.7"},
    {"id": "claude-haiku-4-5-20251001", "display_name": "Claude Haiku 4.5"},
    {"id": "claude-opus-4-1-20250805", "display_name": "Claude Opus 4.1"},
]

# 실측 10개 전체 — apply_discovery 병합 테스트용
_CLAUDE_API_10 = [
    {"id": "claude-sonnet-5", "display_name": "Claude Sonnet 5"},
    {"id": "claude-fable-5", "display_name": "Claude Fable 5"},
    {"id": "claude-opus-4-8", "display_name": "Claude Opus 4.8"},
    {"id": "claude-opus-4-7", "display_name": "Claude Opus 4.7"},
    {"id": "claude-sonnet-4-6", "display_name": "Claude Sonnet 4.6"},
    {"id": "claude-opus-4-6", "display_name": "Claude Opus 4.6"},
    {"id": "claude-opus-4-5-20251101", "display_name": "Claude Opus 4.5"},
    {"id": "claude-haiku-4-5-20251001", "display_name": "Claude Haiku 4.5"},
    {"id": "claude-sonnet-4-5-20250929", "display_name": "Claude Sonnet 4.5"},
    {"id": "claude-opus-4-1-20250805", "display_name": "Claude Opus 4.1"},
]


def _write_cache(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _patch_codex(monkeypatch, *paths: Path) -> None:
    monkeypatch.setattr(model_discovery, "_codex_cache_paths", lambda: list(paths))
    model_discovery.clear_cache()


# ── (a) discover_codex ──────────────────────────────────────────────
def test_discover_codex_from_cache(tmp_path, monkeypatch):
    p = _write_cache(tmp_path / ".codex" / "models_cache.json", _CODEX_CACHE)
    _patch_codex(monkeypatch, p)
    out = discover_codex()
    assert out is not None
    # hide(codex-auto-review) 제외 + priority 오름차순
    assert out["submodels"] == _CODEX_ORDER
    assert out["labels"]["gpt-5.6-sol"] == "GPT-5.6-Sol"
    assert out["labels"]["gpt-5.3-codex-spark"] == "GPT-5.3-Codex-Spark"
    # efforts: sol/terra=ultra 까지, luna=max 까지, 5.5 이하=xhigh 까지
    assert out["efforts"]["gpt-5.6-sol"] == ["low", "medium", "high", "xhigh", "max", "ultra"]
    assert out["efforts"]["gpt-5.6-luna"] == ["low", "medium", "high", "xhigh", "max"]
    assert out["efforts"]["gpt-5.5"] == ["low", "medium", "high", "xhigh"]
    assert "codex-auto-review" not in out["submodels"]


def test_discover_codex_picks_freshest_cache(tmp_path, monkeypatch):
    # 실홈(오래됨) vs 격리홈(최신) — fetched_at 이 최신인 파일을 채택
    old = dict(_CODEX_CACHE)
    old["fetched_at"] = "2026-07-10T00:00:00Z"
    new = {"fetched_at": "2026-07-16T00:00:00Z",
           "models": [{"slug": "gpt-6-nova", "display_name": "GPT-6-Nova", "priority": 1,
                       "visibility": "list",
                       "supported_reasoning_levels": _lv("low", "high")}]}
    p_old = _write_cache(tmp_path / "home" / "models_cache.json", old)
    p_new = _write_cache(tmp_path / "iso" / "models_cache.json", new)
    _patch_codex(monkeypatch, p_old, p_new)
    out = discover_codex()
    assert out["submodels"] == ["gpt-6-nova"]
    # 순서를 바꿔도(최신이 앞에) 동일 — 경로 순서가 아니라 fetched_at 이 기준
    _patch_codex(monkeypatch, p_new, p_old)
    assert discover_codex()["submodels"] == ["gpt-6-nova"]


def test_discover_codex_missing_or_broken(tmp_path, monkeypatch):
    # 캐시 없음 → None
    _patch_codex(monkeypatch, tmp_path / "없음" / "models_cache.json")
    assert discover_codex() is None
    # 깨진 JSON → None (예외 안 샘)
    bad = tmp_path / "bad" / "models_cache.json"
    bad.parent.mkdir(parents=True)
    bad.write_text("json 아님{", encoding="utf-8")
    _patch_codex(monkeypatch, bad)
    assert discover_codex() is None


def test_a_list_read_while_codex_writes_it_is_read_again(tmp_path, monkeypatch):
    """CLI 는 제 목록 파일을 자주 고쳐 쓴다. 반만 읽힌 순간에 새 모델이 없는 모델이 되면 그 모델로 도는 에이전트가 거절된다."""
    path = _write_cache(tmp_path / "models_cache.json", _CODEX_CACHE)
    whole = path.read_text(encoding="utf-8")
    path.write_text(whole[:200], encoding="utf-8")
    _patch_codex(monkeypatch, path)
    monkeypatch.setattr(model_discovery, "time", SimpleNamespace(monotonic=time.monotonic, sleep=lambda _s: path.write_text(whole, encoding="utf-8")))
    assert discover_codex()["submodels"] == _CODEX_ORDER


# ── (b) discover_claude ─────────────────────────────────────────────
def test_discover_claude_success(monkeypatch):
    monkeypatch.setattr(model_discovery, "_fetch_claude_models", lambda: list(_CLAUDE_API_5))
    model_discovery.clear_cache()
    out = discover_claude(wait=True)  # 테스트는 동기 경로로 결정론 확보
    assert out is not None
    # API 순서 그대로 + 라벨 + efforts 는 API 가 안 줌(빈 dict)
    assert out["submodels"] == [m["id"] for m in _CLAUDE_API_5]
    assert out["labels"]["claude-haiku-4-5-20251001"] == "Claude Haiku 4.5"
    assert out["efforts"] == {}


def test_discover_claude_failure_negative_ttl(monkeypatch):
    calls = {"n": 0}

    def _boom():
        calls["n"] += 1
        raise RuntimeError("네트워크 없음")

    monkeypatch.setattr(model_discovery, "_fetch_claude_models", _boom)
    model_discovery.clear_cache()
    assert discover_claude(wait=True) is None
    # 실패도 캐시된다(negative TTL 600s) — 오프라인에서 요청마다 재시도로 안 막히게
    mono, val = model_discovery._cache["claude"]
    assert val is None
    assert discover_claude() is None  # 캐시 히트 경로 — 스레드도 재페치도 없음
    assert calls["n"] == 1  # 두 번째 호출은 캐시 히트 — 재페치 없음
    # negative TTL 이 지나기 전엔 성공 응답이 준비돼도 캐시(None)를 쓴다
    monkeypatch.setattr(model_discovery, "_fetch_claude_models", lambda: list(_CLAUDE_API_5))
    assert discover_claude() is None
    # 캐시 만료를 시뮬레이션(monotonic 을 되감을 수 없어 기록 시각을 밀어냄)
    model_discovery._cache["claude"] = (mono - 601.0, None)
    assert discover_claude(wait=True) is not None


def test_a_list_claude_once_gave_outlives_a_failed_question_and_a_restart(monkeypatch):
    """새 모델로 옮긴 에이전트는 토큰이 끝난 아침에도, 인터넷이 없을 때도, 막 켠 Nabla 에서도 돈다."""
    names = [m["id"] for m in _CLAUDE_API_5]
    asked: list[str] = []

    def answers():
        asked.append("yes")
        return list(_CLAUDE_API_5)

    def fails():
        asked.append("no")
        raise RuntimeError("401")

    def later(seconds):
        at, value = model_discovery._cache["claude"]
        model_discovery._cache["claude"] = (at - seconds, value)

    def restart():
        model_discovery.clear_cache()
        seen = discover_claude()
        if model_discovery._claude_thread is not None:
            model_discovery._claude_thread.join(10)
        return seen["submodels"], seen["labels"]["claude-fable-5"]

    monkeypatch.setattr(model_discovery, "_fetch_claude_models", answers)
    assert discover_claude(wait=True)["submodels"] == names
    monkeypatch.setattr(model_discovery, "_fetch_claude_models", fails)
    later(model_discovery._TTL_CLAUDE_OK)
    assert discover_claude(wait=True)["submodels"] == names and asked == ["yes", "no"]
    later(model_discovery._TTL_CLAUDE_FAIL - 60)
    assert discover_claude(wait=True)["submodels"] == names and asked == ["yes", "no"]      # 실패하면 10분 뒤에 다시 묻는다
    later(60)
    assert discover_claude(wait=True)["submodels"] == names and asked == ["yes", "no", "no"]

    assert (restart(), asked[3:]) == ((names, "Claude Fable 5"), [])                          # 받은 지 6시간이 안 됐으면 다시 켜도 묻지 않는다
    kept = model_discovery._claude_kept()
    os.utime(kept, (time.time() - model_discovery._TTL_CLAUDE_OK - 60,) * 2)
    assert (restart(), asked[3:]) == ((names, "Claude Fable 5"), ["no"])                      # 낡았으면 바로 쓰면서 뒤에서 묻는다


@pytest.mark.parametrize("kept", ["{", "[]", "7", '["claude-opus-9"]', '{"id": "claude-opus-9"}'])
def test_a_kept_list_that_makes_no_sense_is_no_list(tmp_path, monkeypatch, kept):
    path = tmp_path / "claude_models.json"
    path.write_text(kept, encoding="utf-8")
    monkeypatch.setattr(model_discovery, "_claude_kept", lambda: path)
    assert discover_claude(wait=True) is None


def test_discover_claude_nonblocking_background_refresh(monkeypatch):
    """기본(논블로킹) 경로 — 콜드 미스는 즉시 None 반환, 갱신은 백그라운드 스레드가.

    이벤트 루프(async POST /api/runs 경로)를 네트워크가 절대 막지 않게 하는 계약(D31 수정).
    """
    started = threading.Event()

    def _slow_fetch():
        started.wait(10)  # 메인 스레드가 신호할 때까지 '네트워크 중' 흉내
        return list(_CLAUDE_API_5)

    monkeypatch.setattr(model_discovery, "_fetch_claude_models", _slow_fetch)
    model_discovery.clear_cache()
    t0 = time.monotonic()
    assert discover_claude() is None  # 즉시 반환(블로킹 없음) — 폴백(registry)
    assert time.monotonic() - t0 < 5
    th = model_discovery._claude_thread
    assert th is not None and th.is_alive()
    started.set()  # '네트워크 응답 도착'
    th.join(timeout=10)
    assert discover_claude() is not None  # 다음 호출부터 발견분 반영


# ── (c) apply_discovery — additive 병합 ─────────────────────────────
def _registry_like_entries() -> tuple[dict, dict]:
    codex = {"id": "codex", "interface": "cli", "command": "codex",
             "submodels": ["gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna"],
             "efforts": ["none", "low", "medium", "high", "xhigh", "max"]}
    claude = {"id": "claude-code", "interface": "cli", "command": "claude",
              "submodels": ["claude-fable-5", "claude-opus-4-8",
                            "claude-sonnet-5", "claude-haiku-4-5"],
              "submodel_efforts": {"claude-haiku-4-5": ["low", "medium", "high", "max"]}}
    return codex, claude


def test_apply_discovery_merges(tmp_path, monkeypatch):
    p = _write_cache(tmp_path / "models_cache.json", _CODEX_CACHE)
    _patch_codex(monkeypatch, p)
    monkeypatch.setattr(model_discovery, "_fetch_claude_models", lambda: list(_CLAUDE_API_10))
    discover_claude(wait=True)  # 논블로킹 기본 경로라 캐시를 미리 데워 결정론 확보

    codex, claude = _registry_like_entries()
    snap = copy.deepcopy([codex, claude])
    out = apply_discovery([codex, claude])
    m_codex, m_claude = out[0], out[1]

    # codex: registry 3개(순서·기본 선택 보존) + 발견 신규 4개 append(priority 순)
    assert m_codex["submodels"] == ["gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna",
                                    "gpt-5.5", "gpt-5.4", "gpt-5.4-mini",
                                    "gpt-5.3-codex-spark"]
    assert "ultra" in m_codex["submodel_efforts"]["gpt-5.6-sol"]
    # 발견 efforts 는 entry 수준 efforts 와 **합집합** — registry 가 선언한 'none' 이
    # 발견 성공/실패에 따라 사라지면(200↔400 뒤집힘) 안 된다 (리뷰 수정)
    assert "none" in m_codex["submodel_efforts"]["gpt-5.6-sol"]
    assert m_codex["submodel_efforts"]["gpt-5.5"] == [
        "none", "low", "medium", "high", "xhigh", "max"]
    assert m_codex["efforts"] == codex["efforts"]  # entry 수준 efforts 는 그대로
    assert m_codex["submodel_labels"]["gpt-5.6-terra"] == "GPT-5.6-Terra"

    # claude: 계열(opus/sonnet/haiku/fable)별 최신 1개로 축소 — 발견분 구버전은 픽커에서 숨긴다.
    # registry 4개가 각 계열 최신이라 그대로 남고(claude-sonnet-5 > 4-6, claude-opus-4-8 > 4-7…),
    # 무날짜 alias(claude-haiku-4-5)가 같은 버전의 날짜접미사(…-20251001)보다 우선.
    assert m_claude["submodels"] == claude["submodels"]
    assert "claude-opus-4-7" not in m_claude["submodels"]
    assert m_claude["submodel_labels"]["claude-fable-5"] == "Claude Fable 5"
    # 살아남은 submodel 의 registry effort 오버라이드는 유지
    assert m_claude["submodel_efforts"]["claude-haiku-4-5"] == ["low", "medium", "high", "max"]
    # 숨겨진(구버전) submodel 의 efforts/labels 는 정리된다
    assert "claude-haiku-4-5-20251001" not in m_claude["submodel_efforts"]
    assert "claude-opus-4-1-20250805" not in m_claude["submodel_efforts"]

    # 원본 dict 비변경 (deepcopy 검증)
    assert [codex, claude] == snap


def test_a_hidden_older_claude_build_keeps_the_effort_list_the_registry_declares():
    """계열별 최신 1개 정리는 구버전을 픽커에서 숨기지만 레지스트리가 선언한 강도 목록은 남긴다(2026-10-19, claude-haiku-5-5 등재).

    저장된 팀이 고정한 구버전의 게이트(`supported_efforts`)가 그 선언을 읽는다 — 지우면 엔트리 수준 목록(xhigh · ultracode 포함)으로 떨어져
    구버전이 못 받는 강도를 받아들인다. 발견이 얹은 항목(날짜 접미사 id)은 전과 같이 정리된다."""
    from backend.model_discovery import _claude_latest_per_family
    from backend.single import supported_efforts

    entry = {"id": "claude-code", "interface": "cli", "command": "claude",
             "submodels": ["claude-haiku-5-5", "claude-haiku-4-5"],
             "efforts": ["low", "medium", "high", "xhigh", "max"],
             "submodel_efforts": {"claude-haiku-4-5": ["low", "medium", "high", "max"]}}
    merged = copy.deepcopy(entry)
    merged["submodel_efforts"]["claude-haiku-4-5-20251001"] = ["low", "medium", "high", "max"]   # 발견이 날짜 id 에 복사한 것
    out = _claude_latest_per_family(merged, entry)
    assert out["submodels"] == ["claude-haiku-5-5"]                       # 구버전은 픽커에서 숨는다
    assert out["submodel_efforts"] == {"claude-haiku-4-5": ["low", "medium", "high", "max"]}
    assert supported_efforts(out, "claude-haiku-4-5") == ["low", "medium", "high", "max"]   # 숨겨도 게이트는 같은 답
    assert supported_efforts(out, "claude-haiku-5-5") == ["low", "medium", "high", "xhigh", "max"]   # 새 빌드는 엔트리 목록
    assert entry["submodel_efforts"] == {"claude-haiku-4-5": ["low", "medium", "high", "max"]}      # 원본 비변경


@pytest.mark.parametrize("table, listed, newer", [
    ({"claude-opus-5-6": None, "claude-opus-5-5": "claude-opus-5-6", "claude-haiku-5-5": None}, ["claude-opus-5-7", "claude-haiku-5-5"],
     {"claude-opus-5-6": "claude-opus-5-7", "claude-opus-5-5": "claude-opus-5-7"}),
    # 새것이 둘이면 더 높은 판이고, 표가 따로 둔 이름(terra)은 건드리지 않는다
    ({"gpt-6.2-sol": None, "gpt-6-sol": "gpt-6.2-sol", "gpt-6.1-terra": None}, ["gpt-6.2-sol", "gpt-6.4-sol", "gpt-7-sol", "gpt-7-comet"], {"gpt-6.2-sol": "gpt-7-sol", "gpt-6-sol": "gpt-7-sol"}),
    ({"Gemini 4 Neon (High)": None, "Gemini 4 Neon (Low)": None}, ["Gemini 4 Neon", "Gemini 4.5 Neon"], {"Gemini 4 Neon": "Gemini 4.5 Neon"}),
    # 표가 아는 것끼리, 더 낮은 판, 크기를 적은 이름은 견주지 않는다
    ({"gpt-6-astra": None, "gpt-6.3-astra": None, "gpt-oss-120b": None}, ["gpt-6-astra", "gpt-6.3-astra", "gpt-5-astra", "gpt-oss-240b"], {}),
])
def test_a_model_the_catalog_does_not_know_yet_follows_the_one_it_replaces(table, listed, newer, monkeypatch):
    """새 모델이 나온 날 Nabla 를 올리지 않아도 옛 모델을 쓰던 에이전트에게 권할 수 있다."""
    from types import SimpleNamespace

    from backend import model_catalog

    rows = [{"model": model, "superseded_by": by} for model, by in table.items()]
    monkeypatch.setattr(model_catalog, "load", lambda: SimpleNamespace(row_combos=lambda row: rows if row == "mine" else []))
    assert model_discovery.newer_models({"id": "mine", "submodels": listed}) == newer
    assert model_discovery.newer_models({"id": "a model of the user", "submodels": listed}) == {}


def test_what_codex_says_about_an_ending_model_reaches_the_screens(tmp_path, monkeypatch):
    """끝나는 모델은 고르는 목록에서 숨지만 그 뒤를 잇는 것은 Codex 가 스스로 적는다. 목록에 없는 것은 권하지 않는다."""
    from backend.availability import enrich_models

    ending = [{"slug": "gpt-5.5", "visibility": "hide", "upgrade": {"model": "gpt-5.6-sol", "retirement_at": "2027-01-01T00:00:00Z"}}, {"slug": "gpt-5.4", "upgrade": {"model": "gpt-elsewhere"}}]
    kept = [m for m in _CODEX_CACHE["models"] if m["slug"] not in ("gpt-5.5", "gpt-5.4")]
    _patch_codex(monkeypatch, _write_cache(tmp_path / "models_cache.json", {**_CODEX_CACHE, "models": [*kept, *ending]}))
    codex = next(row for row in enrich_models(load_models(REGISTRY)) if row["id"] == "codex")
    assert codex["newer"]["gpt-5.5"] == "gpt-5.6-sol" and "gpt-5.4" not in codex["newer"]


def test_the_rows_chat_reads_know_every_model_the_cli_names(monkeypatch):
    """고르는 목록은 계열마다 최신 하나만 보이지만, 앞의 판으로 저장한 에이전트는 더 새 판이 나온 날에도 그대로 돈다. 선언한 이름이 먼저이고, 받은 행은 고치지 않는다."""
    monkeypatch.setattr(model_discovery, "_fetch_claude_models", lambda: [{"id": "claude-opus-9-2", "display_name": "Claude Opus 9.2"}, {"id": "claude-opus-9-1"}])
    monkeypatch.setattr(model_discovery, "discover_codex", lambda: dict(_CODEX_DISC))
    discover_claude(wait=True)
    codex, claude = _registry_like_entries()
    held = copy.deepcopy([codex, claude])
    rows = with_new_models([codex, claude, {"id": "mine", "interface": "api"}])
    assert rows[1]["submodels"] == [*claude["submodels"], "claude-opus-9-2", "claude-opus-9-1"] and rows[1]["submodel_labels"]["claude-opus-9-2"] == "Claude Opus 9.2"
    assert "claude-opus-9-1" not in apply_discovery([claude])[0]["submodels"]
    assert (rows[0]["submodels"], rows[0]["submodel_efforts"]["gpt-5.5"][-1]) == (_merged_order(codex["submodels"]), "max")
    assert rows[2] == {"id": "mine", "interface": "api"} and [codex, claude] == held


def test_grok_beta_needs_the_current_list_even_if_an_old_cache_names_it(tmp_path, monkeypatch):
    name = "grok-5-beta"
    cache = _write_cache(tmp_path / "models_cache.json", {"models": {
        name: {"info": {"name": "Old label", "reasoning_efforts": [{"value": "high"}]}},
        "grok-other": {"info": {"name": "Other"}},
    }})
    monkeypatch.setattr(model_discovery, "_grok_cache_paths", lambda: [cache])
    base = [row for row in load_models() if row["id"] in ("grok-cli", "grok-acp")]
    assert len(base) == 2
    model_discovery.note_grok_models(f"  - {name}")
    for row in apply_discovery(base):
        assert row["submodel_labels"][name] == "Grok 5 Beta"
        assert row["submodel_efforts"][name] == ["low", "medium", "high", "max"]
    model_discovery.note_grok_models("  * grok-4.7 (default)")
    for row in apply_discovery(base):
        assert name not in row["submodels"] and name not in row["catalog"]["combos"]
        assert name not in row["submodel_labels"] and name not in row["submodel_efforts"]
        assert row["submodel_labels"]["grok-other"] == "Other"


def test_apply_discovery_fallback_when_none(monkeypatch):
    # conftest 기본 상태 = 발견 전부 실패(None) → entry 완전 동일(registry 폴백)
    codex, claude = _registry_like_entries()
    snap = copy.deepcopy([codex, claude])
    out = apply_discovery([codex, claude])
    assert out == snap == with_new_models([codex, claude])
    assert "submodel_labels" not in out[0] and "submodel_labels" not in out[1]


def test_apply_discovery_never_raises(monkeypatch):
    # 발견 함수가 예외를 던져도 카탈로그는 살아야 한다 — 원본 그대로 반환
    def _boom():
        raise RuntimeError("발견 폭발")

    monkeypatch.setattr(model_discovery, "discover_codex", _boom)
    codex, claude = _registry_like_entries()
    assert apply_discovery([codex, claude]) == [codex, claude] == with_new_models([codex, claude])


# ── (d) 통합 — enrich_models 관통 + POST /api/runs effort 게이트 ────
_CODEX_DISC = {
    "submodels": _CODEX_ORDER,
    "labels": {"gpt-5.6-luna": "GPT-5.6-Luna", "gpt-5.5": "GPT-5.5"},
    "efforts": {"gpt-5.6-sol": ["low", "medium", "high", "xhigh", "max", "ultra"],
                "gpt-5.5": ["low", "medium", "high", "xhigh"]},
}


def _merged_order(registry_subs: list[str]) -> list[str]:
    """`_merge_entry` 의 계약 — registry 순서 그대로, 그 뒤에 발견분 중 새 것만(발견 순)."""
    return list(registry_subs) + [s for s in _CODEX_ORDER if s not in registry_subs]


def test_enrich_models_carries_discovery(monkeypatch):
    monkeypatch.setattr(model_discovery, "discover_codex", lambda: dict(_CODEX_DISC))
    from backend.availability import enrich_models

    base = load_models(REGISTRY)
    # 비변경 확인은 '카탈로그가 이 값이다'가 아니라 '호출 전후가 같다' — 라인업이 바뀌어도
    # 이 회귀 잠금이 같이 깨지면 안 된다(리터럴로 박으면 매 모델 갱신마다 빨개진다)
    codex_subs_before = list(base[1]["submodels"])
    by_id = {m["id"]: m for m in enrich_models(base)}
    codex = by_id["codex"]
    # registry 순서가 먼저이고 발견분 중 새 것만 뒤에 붙는다. 기대값도 카탈로그에서 셈한다 — 리터럴로 박았더니
    # 2026-09-28 에 GPT-6 가 카탈로그에 들어오며 이 잠금이 같이 빨개졌다(위 주석이 막으려던 바로 그 일)
    assert codex["submodels"] == _merged_order(codex_subs_before)
    # 표시 이름 - 카탈로그가 적은 이름이 발견한 이름을 이긴다(캐시가 있는 기계에서만 이름이 달라지지 않게, `_merge_entry`).
    # 카탈로그가 이름을 적지 않은 모델은 발견한 이름이 그대로 실린다
    assert codex["submodel_labels"]["gpt-5.6-luna"] == "GPT-5.6 Luna"
    assert codex["submodel_labels"]["gpt-5.5"] == "GPT-5.5"
    assert "ultra" in codex["submodel_efforts"]["gpt-5.6-sol"]
    # 기존 계산 필드(availability/efforts)도 그대로 얹힌다
    assert "available" in codex and "efforts" in codex
    # registry 원본 dict 는 비변경 — list_models 반복 호출 시 누적 오염 방지
    assert base[1]["submodels"] == codex_subs_before


def _mock_factory(entry):
    return MockAdapter(entry)


@pytest.fixture
def app(tmp_path, monkeypatch):
    # tests/test_usage.py·test_single_model.py 의 app fixture 패턴 재사용
    import shutil

    shutil.copytree(REGISTRY, tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    from backend.main import create_app

    a = create_app()
    a.state.adapter_factory = _mock_factory
    return a


async def _wait_run(c, run_id, timeout=10.0):
    for _ in range(int(timeout / 0.1)):
        r = (await c.get(f"/api/runs/{run_id}")).json()
        if r.get("status") in ("completed", "failed", "aborted_budget", "timeout", "stopped"):
            return r
        await asyncio.sleep(0.1)
    raise AssertionError("run 이 끝나지 않음")


async def test_run_effort_gate_uses_discovered_efforts(app, monkeypatch):
    monkeypatch.setattr(model_discovery, "discover_codex", lambda: dict(_CODEX_DISC))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        # 발견된 submodel_efforts: sol 은 ultra 지원 → 400 아님(정상 실행)
        r = await c.post("/api/runs", json={
            "query": "q", "model_id": "codex",
            "submodel": "gpt-5.6-sol", "effort": "ultra"})
        assert r.status_code == 200, r.text
        run = await _wait_run(c, r.json()["run_id"])
        assert run["status"] == "completed"
        node = run["structure"]["graph"]["nodes"][0]
        assert node["model"] == {"id": "codex", "submodel": "gpt-5.6-sol"}
        assert node["effort"] == "ultra"
        # gpt-5.5 는 xhigh 까지 → ultra 는 400
        r2 = await c.post("/api/runs", json={
            "query": "q", "model_id": "codex",
            "submodel": "gpt-5.5", "effort": "ultra"})
        assert r2.status_code == 400
        assert "effort" in r2.json()["detail"]
        # Codex 는 미지원 'none' 을 제공하지 않는다 — 캐시 유무와 무관하게 400 으로 거절한다
        r3 = await c.post("/api/runs", json={
            "query": "q", "model_id": "codex",
            "submodel": "gpt-5.6-sol", "effort": "none"})
        assert r3.status_code == 400
        assert "effort" in r3.json()["detail"]


async def test_a_newly_cataloged_codex_model_keeps_the_efforts_discovery_let_it_store(app, monkeypatch):
    """새로 카탈로그에 올린 Codex 넷은 벤더 모델 캐시가 지원하는 단계(low~ultra, gpt-6.3-astra 는 persistent 포함)만 허용하고,
    지원하지 않는 `none` 은 캐시 유무와 무관하게 400 으로 거절한다."""
    frozen = json.loads((Path(__file__).parent / "fixtures" / "model-names-2026-12-12.json").read_text(encoding="utf-8"))["rows"]["codex"]
    row = next(m for m in load_models(REGISTRY) if m["id"] == "codex")
    fresh = [name for name in row["submodels"] if name not in frozen["names"]]
    assert fresh == ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra"]
    # 벤더 캐시가 알리는 단계 — 전 모델 low 부터 시작(none 없음)
    vendor = {name: list(row["submodel_efforts"][name]) for name in fresh}
    assert all(levels[0] == "low" and "none" not in levels for levels in vendor.values())
    disc = {"submodels": fresh, "labels": {}, "efforts": vendor}

    async def post(submodel: str, effort: str) -> int:
        r = await c.post("/api/runs", json={"query": "q", "model_id": "codex", "submodel": submodel, "effort": effort})
        if r.status_code == 200:
            assert (await _wait_run(c, r.json()["run_id"]))["status"] == "completed"
        return r.status_code

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        for cached in (True, False):
            monkeypatch.setattr(model_discovery, "discover_codex", (lambda: copy.deepcopy(disc)) if cached else (lambda: None))
            for name in fresh:
                assert await post(name, "none") == 400, (name, cached)
                assert await post(name, "low") == 200, (name, cached)
                assert await post(name, "ultra") == 200, (name, cached)
            assert await post("gpt-6.3-astra", "persistent") == 200, cached
            assert await post("gpt-6.2-sol", "persistent") == 400, cached     # 그 모델이 받지 않는 단계는 그대로 거절한다
            assert await post("gpt-6.1-sol", "none") == 400, cached


async def test_registry_models_endpoint_exposes_discovery(app, monkeypatch):
    # GET /api/registry/models (웹 픽커 60s 폴링 경로)에도 발견분이 실린다
    monkeypatch.setattr(model_discovery, "discover_codex", lambda: dict(_CODEX_DISC))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/api/registry/models")
        assert r.status_code == 200
        payload = r.json()
        rows = payload.get("models") if isinstance(payload, dict) else payload
        codex = next(m for m in rows if m["id"] == "codex")
        base = load_models(REGISTRY)
        registry_subs = next(m for m in base if m["id"] == "codex")["submodels"]
        assert codex["submodels"] == _merged_order(registry_subs)
        assert codex["submodel_labels"]["gpt-5.6-luna"] == "GPT-5.6 Luna" and codex["submodel_labels"]["gpt-5.5"] == "GPT-5.5"
