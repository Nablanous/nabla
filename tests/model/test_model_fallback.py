"""실행 중 모델 폴리백 — 주 모델 쿼터 소진/실패 시 fallback_models 후보가 이어받는다."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend import storage, usage
from backend.executor import team_runner
from backend.executor.adapters.mock import MockAdapter
from backend.executor.team_runner import TeamRunner
from backend.schema.validator import validate_structure

from _paths import REPO_ROOT
from _models import load_models


ROOT = REPO_ROOT
REGISTRY = ROOT / "registry"
MODELS = load_models(REGISTRY)


@pytest.fixture(autouse=True)
def _hermetic_usage(monkeypatch):
    """usage.snapshot 이 실파일/네트워크를 읽지 않게 기본 밀폐 — 임계 시나리오는 개별 테스트가 덮어쓴다."""
    monkeypatch.setattr(usage, "snapshot", lambda refresh=False: {"providers": {}})


def _struct(fallback_models, primary=None, **node_kw):
    node = {
        "id": "worker",
        "model": primary or {"id": "kimi", "submodel": "quota-fail"},
        "role_prompt": "답하라",
        "fallback_models": fallback_models,
    }
    node.update(node_kw)
    return {
        "meta": {"id": "fb-test", "name": "fb-test", "status": "draft"},
        "graph": {"nodes": [node], "final_output": "worker"},
        "policy": {},
    }


def _run(struct, tmp_path, events=None, factory=None, adapters=None):
    events = events if events is not None else []

    def default_factory(entry):
        a = MockAdapter(entry)
        if adapters is not None:
            adapters[entry["id"]] = a
        return a

    runner = TeamRunner(
        struct, "테스트 질문",
        registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=factory or default_factory, models=MODELS,
        timeout_grace=0.0, event_cb=lambda t, d: events.append({"event": t, **d}),
    )
    return asyncio.run(runner.run()), events


# ── (a) quota 실패 → 폴리백 성공 ────────────────────────────────────
def test_quota_failure_falls_back_and_completes(tmp_path):
    run, events = _run(_struct([{"id": "claude-code"}]), tmp_path)
    assert run["status"] == "completed"
    # 전환 기록(run.json) + 이벤트
    fb = run["model_fallbacks"]
    assert len(fb) == 1
    assert fb[0]["node"] == "worker" and fb[0]["from"] == "kimi" and fb[0]["to"] == "claude-code"
    assert fb[0]["reason"] == "quota"
    assert any(e["event"] == "model_fallback" and e.get("to") == "claude-code" for e in events)
    # 최종 출력은 폴리백 모델 것 — mock 응답에 model_id 가 박힘
    assert "claude-code" in run["final_output"]
    # submodel 미지정 폴리백 = registry cli_model 로 실명화 — 실제 실행과 일치. 값은 카탈로그에서 읽는다
    # (모델 이름을 리터럴로 박으면 카탈로그를 갱신할 때마다 이 잠금이 같이 빨개진다)
    cli_model = next(m for m in MODELS if m["id"] == "claude-code")["cli_model"]
    assert run["model_resolution"]["worker"] == f"claude-code:{cli_model}"
    # 쿼터 실패는 같은 모델 재시도 없이 즉시 중단(주 1회 + 폴리백 1회)
    assert run["totals"]["calls"] == 2
    # run.json 파일에도 영속됨
    run_file = next(tmp_path.rglob("run.json"))
    assert json.loads(run_file.read_text(encoding="utf-8"))["model_fallbacks"] == fb


# ── (b) 후보 전부 실패 → run failed ─────────────────────────────────
def test_all_candidates_fail_run_fails(tmp_path):
    s = _struct([
        {"id": "claude-code", "submodel": "always-fail"},
        {"id": "codex", "submodel": "always-fail"},
    ])
    run, _ = _run(s, tmp_path)
    assert run["status"] == "failed"
    assert [f["to"] for f in run["model_fallbacks"]] == ["claude-code", "codex"]
    assert run["model_fallbacks"][0]["reason"] == "quota"
    assert run["model_fallbacks"][1]["reason"] == "failure"  # 후보의 일반 실패로 연쇄
    assert run["totals"]["calls"] == 3  # 주 1 + 후보 2(후보당 1회)
    last = run["node_executions"][-1]
    assert last["status"] == "failed" and last["model"] == "codex"


# ── (c) settings enabled=False → 폴리백 없이 실패 ───────────────────
def test_fallback_disabled_by_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(team_runner, "RETRY_PAUSE_S", 0.0)          # 이어받을 모델이 없으니 쉬었다가 같은 모델을 다시 부른다(D864)
    monkeypatch.setattr(
        storage, "app_settings",
        lambda: {"model_fallback": {"enabled": False, "proactive_threshold": 95}},
    )
    run, events = _run(_struct([{"id": "claude-code"}]), tmp_path)
    assert run["status"] == "failed"
    assert run["model_fallbacks"] == []
    assert not any(e["event"] == "model_fallback" for e in events)


# ── (d) 사전 threshold 체크 — 첫 시도부터 폴리백 / 미초과 시 주 모델 유지 ──
def test_proactive_threshold_skips_primary(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "snapshot", lambda refresh=False: {
        "providers": {"kimi": {"windows": [{"percent": 99, "is_active": True}]}},
    })
    adapters: dict = {}
    run, events = _run(_struct([{"id": "claude-code"}], primary={"id": "kimi"}),
                       tmp_path, adapters=adapters)
    assert run["status"] == "completed"
    fb = run["model_fallbacks"]
    assert len(fb) == 1 and fb[0]["reason"] == "proactive_quota"
    assert fb[0]["from"] == "kimi" and fb[0]["to"] == "claude-code"
    assert "claude-code" in run["final_output"]
    # 주 모델은 한 번도 호출되지 않음(어댑터 생성조차 안 되거나 카운트 0)
    assert run["totals"]["calls"] == 1
    assert not adapters.get("kimi") or not adapters["kimi"]._counts
    assert any(e["event"] == "model_fallback" for e in events)


def test_proactive_threshold_not_exceeded_keeps_primary(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "snapshot", lambda refresh=False: {
        "providers": {"kimi": {"windows": [{"percent": 10, "is_active": True}]}},
    })
    run, _ = _run(_struct([{"id": "claude-code"}], primary={"id": "kimi"}), tmp_path)
    assert run["status"] == "completed"
    assert run["model_fallbacks"] == []
    assert "kimi" in run["final_output"]
    assert run["totals"]["calls"] == 1


# ── (e) timeout 은 재시도 없이 폴리백으로 ───────────────────────────
def test_timeout_goes_straight_to_fallback(tmp_path):
    def factory(entry):
        if entry["id"] == "kimi":
            return MockAdapter(entry, hang_nodes={"worker"})
        return MockAdapter(entry)

    s = _struct([{"id": "claude-code"}], primary={"id": "kimi"}, timeout_seconds=1)
    run, events = _run(s, tmp_path, factory=factory)
    assert run["status"] == "completed"
    fb = run["model_fallbacks"]
    assert len(fb) == 1 and fb[0]["reason"] == "timeout"
    assert "claude-code" in run["final_output"]
    # timeout 재시도 없음: 주 1회 + 폴리백 1회
    assert run["totals"]["calls"] == 2


# ── (f) validator — fallback_models 수용 + 잘못된 참조 거부 ─────────
def _validatable(fallback_models):
    return {
        "meta": {"id": "t", "name": "t", "status": "draft"},
        "graph": {
            "nodes": [{
                "id": "a", "model": {"id": "kimi"}, "role_prompt": "x",
                "fallback_models": fallback_models,
            }],
            "final_output": "a",
        },
        "policy": {},
    }


def test_validator_accepts_fallback_models():
    res = validate_structure(
        _validatable([{"id": "claude-code"}, {"tier": "mid"}]), registry_dir=REGISTRY)
    assert res.valid, res.errors


def test_validator_rejects_unknown_fallback_model_id():
    res = validate_structure(_validatable([{"id": "no-such-model"}]), registry_dir=REGISTRY)
    assert not res.valid
    assert any("no-such-model" in e for e in res.errors)


def test_validator_rejects_too_many_fallback_models():
    res = validate_structure(
        _validatable([{"id": "claude-code"}] * 5), registry_dir=REGISTRY)
    assert not res.valid  # schema maxItems 4
    assert any("fallback" in e.lower() for e in res.errors)
