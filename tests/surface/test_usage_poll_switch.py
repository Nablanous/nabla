"""벤더 사용량 폴링 — 설정 키 `usage_poll`(기본 켬, S19)을 주기마다 다시 읽고, env `NABLA_USAGE_POLL` 이 있으면 그것이 이긴다.

같은 기계에서 개발 상주와 설치본이 같이 돌면 두 백엔드가 같은 실홈 자격증명으로 벤더 사용량 API 를 부른다. 그래서 끌 수 있다 —
설치본은 켠 채 뜨고 Settings › Usage polling 으로 끄며, 이 기계에서만 굽고 도는 판(시험판 · 개발 실행)은 셸이 env `0` 으로 끈다
(마스터 플랜 4-17). 끄면 사용량 조회만 멈추고 모델 목록 예열은 남는다. env 도 설정도 없으면 지금과 똑같아야 한다(상주 · 테스트 무변경).
"""
from __future__ import annotations

import json
import shutil
import threading
import time

import pytest
from starlette.testclient import TestClient

from backend import main as main_mod
from backend import storage, usage
from backend.main import create_app

from _optional import needs_seed_roster
from _paths import REPO_ROOT


@pytest.fixture
def isolated_root(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    monkeypatch.delenv("NABLA_MOCK", raising=False)     # mock 이면 예열 루프 자체가 안 돈다
    return tmp_path


def _counting(monkeypatch):
    calls = {"snapshot": 0, "models": 0}
    warmed = threading.Event()

    def snapshot(*_a, **_k):
        calls["snapshot"] += 1
        return {}

    def list_models(*_a, **_k):
        calls["models"] += 1
        warmed.set()
        return []

    monkeypatch.setattr(usage, "snapshot", snapshot)
    monkeypatch.setattr(storage, "list_models", list_models)
    return calls, warmed


def test_usage_poll_off_skips_the_vendor_snapshot_but_still_warms_models(isolated_root, monkeypatch):
    monkeypatch.setenv("NABLA_USAGE_POLL", "0")
    calls, warmed = _counting(monkeypatch)
    with TestClient(create_app()):
        assert warmed.wait(10), "모델 목록 예열이 돌지 않았다"
    assert calls["models"] >= 1
    assert calls["snapshot"] == 0


def test_usage_poll_stays_on_without_the_env(isolated_root, monkeypatch):
    monkeypatch.delenv("NABLA_USAGE_POLL", raising=False)
    calls, warmed = _counting(monkeypatch)
    with TestClient(create_app()):
        assert warmed.wait(10), "모델 목록 예열이 돌지 않았다"
        for _ in range(100):
            if calls["snapshot"]:
                break
            threading.Event().wait(0.05)
    assert calls["snapshot"] >= 1


# ── 설정 키(S19) — 주기를 줄여 몇 주기 안에 잰다 ────────────────────────────────────────────
@pytest.fixture
def fast_period(monkeypatch):
    monkeypatch.setattr(main_mod, "USAGE_POLL_PERIOD", 0.02)


def _set_choice(root, value) -> None:
    """tmp registry 의 settings.json 에 `usage_poll` 을 적는다(다른 칸은 그대로)."""
    p = root / "registry" / "settings.json"
    doc = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    doc["usage_poll"] = value
    p.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def _until(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        threading.Event().wait(0.02)
    return bool(predicate())


def test_the_setting_turns_the_poll_off_without_the_env(isolated_root, monkeypatch, fast_period):
    """설치본의 Settings › Usage polling 끔 — env 없이 설정 키만으로 사용량 조회가 멈추고 예열은 돈다."""
    monkeypatch.delenv("NABLA_USAGE_POLL", raising=False)
    _set_choice(isolated_root, False)
    calls, _warmed = _counting(monkeypatch)
    with TestClient(create_app()):
        assert _until(lambda: calls["models"] >= 5), "예열 루프가 몇 주기를 돌지 않았다"
    assert calls["snapshot"] == 0


def test_the_setting_turns_the_poll_back_on_without_a_restart(isolated_root, monkeypatch, fast_period):
    """토글(PUT)은 다음 주기에 먹는다 — 루프가 주기마다 설정을 다시 읽는다. 다시 끄면 다시 멈춘다."""
    monkeypatch.delenv("NABLA_USAGE_POLL", raising=False)
    _set_choice(isolated_root, False)
    calls, _warmed = _counting(monkeypatch)
    with TestClient(create_app()) as c:
        assert _until(lambda: calls["models"] >= 3) and calls["snapshot"] == 0
        assert c.put("/api/settings", json={"usage_poll": True}).status_code == 200
        assert _until(lambda: calls["snapshot"] >= 1), "다시 켠 설정이 재시작 없이 먹지 않았다"
        assert c.put("/api/settings", json={"usage_poll": False}).status_code == 200
        settled = calls["models"]
        assert _until(lambda: calls["models"] >= settled + 2)          # PUT 앞에 설정을 읽은 주기가 끝날 때까지
        stopped = calls["snapshot"]
        mark = calls["models"]
        assert _until(lambda: calls["models"] >= mark + 4)
        assert calls["snapshot"] == stopped, "다시 끈 설정이 재시작 없이 먹지 않았다"


def test_env_zero_overrides_a_setting_that_says_on(isolated_root, monkeypatch, fast_period):
    """셸이 시험판 · 개발 실행에 주는 `0` 은 설정(켬)보다 세다 — 이 기계의 판은 설정과 무관하게 끈다."""
    monkeypatch.setenv("NABLA_USAGE_POLL", "0")
    _set_choice(isolated_root, True)
    calls, _warmed = _counting(monkeypatch)
    with TestClient(create_app()):
        assert _until(lambda: calls["models"] >= 5)
    assert calls["snapshot"] == 0


def test_an_unreadable_settings_file_keeps_the_last_choice(isolated_root, monkeypatch, fast_period):
    """쓰다 만 파일 · 공유 위반 한 번에 이 기계의 "끔" 이 한 주기 켜지지 않는다 — 못 읽은 주기는 기본값(켬)이 아니라 앞 값을 쓴다."""
    monkeypatch.delenv("NABLA_USAGE_POLL", raising=False)
    _set_choice(isolated_root, False)
    calls, _warmed = _counting(monkeypatch)
    reads: list = []
    choice = storage.usage_poll_choice

    def recording():
        got = choice()
        reads.append(got)
        return got

    monkeypatch.setattr(storage, "usage_poll_choice", recording)
    with TestClient(create_app()):
        assert _until(lambda: False in reads)
        (isolated_root / "registry" / "settings.json").write_text("{ not json", encoding="utf-8")
        start = len(reads)
        assert _until(lambda: reads[start:].count(None) >= 3), "깨진 파일을 다시 읽은 주기가 없다"
    assert calls["snapshot"] == 0


def test_poll_interval_change_wakes_running_loop_without_a_restart(isolated_root, monkeypatch):
    """긴 폴링 주기(3600초)로 잠든 예열 루프가 PUT /api/settings 로 주기를 줄이면 재시작 없이 즉시 깨어난다."""
    monkeypatch.delenv("NABLA_USAGE_POLL", raising=False)
    monkeypatch.delenv(storage.USAGE_POLL_INTERVAL_ENV, raising=False)
    monkeypatch.setattr(main_mod, "STARTUP_WARM_DELAY", 0.0)
    monkeypatch.setattr(storage, "USAGE_POLL_INTERVAL_MIN_S", 1)
    p = isolated_root / "registry" / "settings.json"
    doc = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    doc["usage_poll"] = True
    doc["usage_poll_interval_s"] = 3600
    p.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")

    calls, _warmed = _counting(monkeypatch)
    with TestClient(create_app()) as c:
        assert _until(lambda: calls["snapshot"] >= 1), "첫 사용량 폴링이 돌지 않았다"
        first = calls["snapshot"]
        # 3600초 대기 중 PUT /api/settings 로 1초로 단축 -> 재시작 없이 즉시 반영
        assert c.put("/api/settings", json={"usage_poll_interval_s": 1}).status_code == 200
        assert _until(lambda: calls["snapshot"] > first, timeout=5.0), "단축한 폴링 주기가 재시작 없이 먹지 않았다"
        # 다시 3600초로 늘리면 더 이상 매초 돌지 않는다
        assert c.put("/api/settings", json={"usage_poll_interval_s": 3600}).status_code == 200
        settled = calls["snapshot"]
        threading.Event().wait(0.3)
        assert calls["snapshot"] <= settled + 1


def test_provider_disable_in_engine_settings_stops_polling_immediately_without_restart(
    isolated_root, monkeypatch, fast_period, unsealed_usage_snapshot
):
    """실행 중인 앱에서 settings.json 의 providerInstances.antigravity.enabled=false 를 적용하면
    재시작 없이 즉시 agy 폴링이 멈추고, 다시 true 로 바꾸면 즉시 재개한다."""
    monkeypatch.delenv("NABLA_USAGE_POLL", raising=False)
    monkeypatch.setattr(storage, "root", lambda: isolated_root)
    monkeypatch.setattr(storage, "list_models", lambda *_a, **_k: [])
    engine_home = isolated_root / "engine"
    settings_path = engine_home / "userdata" / "settings.json"
    settings_path.parent.mkdir(parents=True)
    monkeypatch.setenv("NABLA_ENGINE_HOME", str(engine_home))
    monkeypatch.setattr(usage, "_TTL", {k: 0.0 for k in usage._TTL})

    counts = {"antigravity": 0, "claude": 0}
    noop = lambda force=False: {"status": "no_data", "windows": [], "as_of": None}

    def fake_agy(force=False):
        counts["antigravity"] += 1
        return {"status": "ok", "windows": [], "as_of": None}

    def fake_claude(force=False):
        counts["claude"] += 1
        return {"status": "ok", "windows": [], "as_of": None}

    monkeypatch.setattr(usage, "antigravity_usage", fake_agy)
    monkeypatch.setattr(usage, "claude_usage", fake_claude)
    monkeypatch.setattr(usage, "codex_usage", noop)
    monkeypatch.setattr(usage, "kimi_usage", noop)
    monkeypatch.setattr(usage, "_grok_provider", lambda force=False, **_k: noop())
    from backend import usage_sources
    monkeypatch.setattr(usage_sources, "cursor_usage", noop)
    monkeypatch.setattr(usage_sources, "gemini_usage", noop)

    with TestClient(create_app()) as c:
        assert _until(lambda: counts["antigravity"] >= 2 and counts["claude"] >= 2)
        # 실행 중에 settings.json 에서 antigravity 비활성화
        settings_path.write_text(
            json.dumps({"providerInstances": {"antigravity": {"driver": "antigravity", "enabled": False}}}),
            encoding="utf-8",
        )
        claude_at_disable = counts["claude"]
        assert _until(lambda: counts["claude"] >= claude_at_disable + 2)
        agy_stopped = counts["antigravity"]
        claude_mark = counts["claude"]
        assert _until(lambda: counts["claude"] >= claude_mark + 4)
        assert counts["antigravity"] == agy_stopped, "비활성화 뒤에도 antigravity 폴링이 계속 돌았다"
        cached = c.get("/api/usage?cached_only=1").json()
        assert cached["providers"]["antigravity"]["disabled"] is True

        # 실행 중에 다시 활성화하면 재시작 없이 즉시 폴링 재개
        settings_path.write_text(
            json.dumps({"providerInstances": {"antigravity": {"driver": "antigravity", "enabled": True}}}),
            encoding="utf-8",
        )
        assert _until(lambda: counts["antigravity"] > agy_stopped), "재활성화 뒤 antigravity 폴링이 재개되지 않았다"


@needs_seed_roster
def test_roster_enable_wakes_sleeping_poll_loop_immediately(isolated_root, monkeypatch, unsealed_usage_snapshot):
    """긴 폴링 주기(3600초) 대기 중에도 로스터에서 프로바이더를 다시 켜면 재시작 없이 즉시 깨어나 폴링한다."""
    from backend import roster

    monkeypatch.delenv("NABLA_USAGE_POLL", raising=False)
    monkeypatch.delenv(storage.USAGE_POLL_INTERVAL_ENV, raising=False)
    monkeypatch.setattr(main_mod, "STARTUP_WARM_DELAY", 0.0)
    monkeypatch.setattr(storage, "root", lambda: isolated_root)
    monkeypatch.setattr(storage, "list_models", lambda *_a, **_k: [])
    monkeypatch.setattr(usage, "_TTL", {k: 0.0 for k in usage._TTL})

    settings_p = isolated_root / "registry" / "settings.json"
    doc = json.loads(settings_p.read_text(encoding="utf-8")) if settings_p.is_file() else {}
    doc["usage_poll"] = True
    doc["usage_poll_interval_s"] = 3600
    settings_p.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")

    # 처음엔 agy 에이전트를 꺼 둔다
    agy_path = isolated_root / "registry" / "roster" / "agy.json"
    agy_doc = json.loads(agy_path.read_text(encoding="utf-8"))
    agy_doc["enabled"] = False
    agy_path.write_text(json.dumps(agy_doc, indent=2) + "\n", encoding="utf-8")

    counts = {"antigravity": 0, "claude": 0}
    noop = lambda force=False: {"status": "no_data", "windows": [], "as_of": None}
    monkeypatch.setattr(usage, "antigravity_usage", lambda force=False: (counts.__setitem__("antigravity", counts["antigravity"] + 1) or {"status": "ok", "windows": [], "as_of": None}))
    monkeypatch.setattr(usage, "claude_usage", lambda force=False: (counts.__setitem__("claude", counts["claude"] + 1) or {"status": "ok", "windows": [], "as_of": None}))
    monkeypatch.setattr(usage, "codex_usage", noop)
    monkeypatch.setattr(usage, "kimi_usage", noop)
    monkeypatch.setattr(usage, "_grok_provider", lambda force=False, **_k: noop())
    from backend import usage_sources
    monkeypatch.setattr(usage_sources, "cursor_usage", noop)
    monkeypatch.setattr(usage_sources, "gemini_usage", noop)

    with TestClient(create_app()):
        assert _until(lambda: counts["claude"] >= 1)
        assert counts["antigravity"] == 0
        # 3600초 대기 중에 roster.save_agent 로 agy 를 다시 켠다 -> 알림으로 즉시 깨어나 폴링
        roster.save_agent({**agy_doc, "enabled": True})
        assert _until(lambda: counts["antigravity"] >= 1, timeout=5.0), "로스터 재활성화가 대기 루프를 깨우지 않았다"
