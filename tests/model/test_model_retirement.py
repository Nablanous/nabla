"""모델 은퇴(retire_after) — 벤더가 은퇴시킨 모델이 조용히 404 나는 것을 막는다.

가용성 감지(which/auth_file)만으로는 은퇴를 못 잡는다. CLI 는 설치돼 있고 로그인도
돼 있으므로 "사용 가능"으로 판정되는데, 그 모델명을 넘기면 실행 중에 죽는다.

날짜를 인자로 주입해 테스트가 실제 오늘 날짜에 의존하지 않게 한다.
"""
from __future__ import annotations

from datetime import date

from backend import harness_catalog
from backend import availability as av

TODAY = date(2026, 7, 30)

CLI_ENTRY = {
    "id": "claude-code",
    "interface": "cli",
    "command": "claude",
    "cli_model": "claude-live",
    "submodels": ["claude-live", "claude-doomed", "claude-soon"],
    "retire_after": {"claude-doomed": "2026-07-01", "claude-soon": "2026-08-20"},
}

API_ENTRY = {
    "id": "some-api",
    "interface": "api",
    "api": {"format": "openai_compat", "base_url": "https://x/v1", "api_key_env": "X_KEY",
            "model": "m-doomed"},
    "retire_after": {"m-doomed": "2026-07-01"},
}


def _struct(node_model: dict) -> dict:
    return {"graph": {"nodes": [{"id": "n1", "model": node_model}]}}


# ── 날짜 계산 ────────────────────────────────────────────────────────────────

def test_days_until_retire_signs():
    assert av.days_until_retire(CLI_ENTRY, "claude-doomed", today=TODAY) == -29
    assert av.days_until_retire(CLI_ENTRY, "claude-soon", today=TODAY) == 21
    # 은퇴일 미기록 / 모델명 없음 → None (기록 없음과 "안 은퇴함"을 구분한다)
    assert av.days_until_retire(CLI_ENTRY, "claude-live", today=TODAY) is None
    assert av.days_until_retire(CLI_ENTRY, None, today=TODAY) is None


def test_retire_map_ignores_malformed_dates():
    """카탈로그 오타가 실행을 막으면 안 된다 — 조용히 버린다.

    단 ISO 기본형(20260805)은 같은 날짜를 뜻하므로 받아들인다(date.fromisoformat 동작).
    """
    entry = {"retire_after": {"a": "2026-08-05", "b": "내일", "c": None,
                              "d": 20260805, "e": "2026-13-01"}}
    m = av.retire_map(entry)
    assert set(m) == {"a", "d"}
    assert m["a"] == m["d"] == date(2026, 8, 5)


def test_retiring_models_only_within_threshold():
    r = av.retiring_models(CLI_ENTRY, today=TODAY)
    assert r == {"claude-doomed": -29, "claude-soon": 21}
    # 임계 밖(60일 초과)은 조용하다
    far = {"retire_after": {"x": "2027-01-01"}}
    assert av.retiring_models(far, today=TODAY) == {}


def test_default_model_name_by_interface():
    assert av.default_model_name(CLI_ENTRY) == "claude-live"
    assert av.default_model_name(API_ENTRY) == "m-doomed"


# ── 엔트리 가용성 ────────────────────────────────────────────────────────────

def test_entry_unavailable_when_default_model_retired(monkeypatch):
    """기본 모델이 은퇴하면 CLI 가 설치돼 있어도 미가용이어야 한다."""
    monkeypatch.setattr(harness_catalog, "installed_path", lambda _c: "/usr/bin/claude")
    av.clear_cache()

    dead = dict(CLI_ENTRY, cli_model="claude-doomed")
    ok, reason = av.check_availability(dead)
    assert ok is False
    assert "retired" in reason and "claude-doomed" in reason

    # 기본이 멀쩡하면 평소대로 통과(은퇴한 submodel 이 있어도 엔트리는 살아있다)
    av.clear_cache()
    ok, _ = av.check_availability(CLI_ENTRY)
    assert ok is True


def test_retirement_beats_manual_override_order(monkeypatch):
    """수동 비활성이 먼저다 — 은퇴 검사가 그걸 덮어쓰지 않는다."""
    monkeypatch.setattr(harness_catalog, "installed_path", lambda _c: "/usr/bin/claude")
    av.clear_cache()
    entry = dict(CLI_ENTRY, cli_model="claude-doomed", available=False,
                 unavailable_reason="벤더 정책")
    ok, reason = av.check_availability(entry)
    assert ok is False and reason == "벤더 정책"


# ── 프리플라이트 ─────────────────────────────────────────────────────────────

def test_preflight_blocks_retired_submodel():
    models = [dict(CLI_ENTRY, available=True)]
    bad = av.unavailable_models_in(
        _struct({"id": "claude-code", "submodel": "claude-doomed"}), models, today=TODAY)
    assert len(bad) == 1 and "claude-doomed" in bad[0] and "retired" in bad[0]


def test_preflight_allows_live_and_soon_to_retire_submodel():
    models = [dict(CLI_ENTRY, available=True)]
    for sub in ("claude-live", "claude-soon"):
        assert av.unavailable_models_in(
            _struct({"id": "claude-code", "submodel": sub}), models, today=TODAY) == []


def test_preflight_unavailable_entry_still_reported_once():
    """엔트리가 통째로 미가용이면 그 사유만 보고한다(은퇴 사유와 중복 출력하지 않는다)."""
    models = [dict(CLI_ENTRY, available=False, availability_reason="CLI 미설치")]
    bad = av.unavailable_models_in(
        _struct({"id": "claude-code", "submodel": "claude-doomed"}), models, today=TODAY)
    assert bad == ["Node 'n1' → claude-code: CLI 미설치"]


def test_warnings_only_for_alive_but_soon():
    models = [dict(CLI_ENTRY, available=True)]
    warn = av.retirement_warnings_in(
        _struct({"id": "claude-code", "submodel": "claude-soon"}), models, today=TODAY)
    assert len(warn) == 1 and "in 21d" in warn[0]

    # 이미 은퇴한 건 경고가 아니라 차단 대상이므로 경고에 안 뜬다
    assert av.retirement_warnings_in(
        _struct({"id": "claude-code", "submodel": "claude-doomed"}), models, today=TODAY) == []
    # 은퇴일 미기록이면 조용하다
    assert av.retirement_warnings_in(
        _struct({"id": "claude-code", "submodel": "claude-live"}), models, today=TODAY) == []


def test_warning_falls_back_to_default_model_when_no_submodel():
    """submodel 을 안 쓴 노드는 기본 모델의 은퇴일을 봐야 한다."""
    models = [dict(CLI_ENTRY, cli_model="claude-soon", available=True)]
    warn = av.retirement_warnings_in(_struct({"id": "claude-code"}), models, today=TODAY)
    assert len(warn) == 1 and "claude-soon" in warn[0]


# ── 카탈로그 계약 ────────────────────────────────────────────────────────────

def test_enrich_exposes_retiring_field():
    """UI·API 가 볼 수 있게 enrich 결과에 실린다."""
    out = av.enrich_models([dict(CLI_ENTRY)])
    assert "retiring" in out[0]
    assert out[0] is not CLI_ENTRY  # 원본 불변


def test_real_registry_retire_dates_parse():
    """실 카탈로그에 적힌 은퇴일이 파싱되는지 — 오타가 조용히 무시되는 걸 막는다."""
    from backend import storage

    for m in storage.list_models():
        raw = m.get("retire_after") or {}
        assert len(av.retire_map(m)) == len(raw), f"{m['id']}: retire_after 날짜 형식 오류 {raw}"
