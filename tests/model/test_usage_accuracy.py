"""사용량 실측 정확도 개편 검증 — 어댑터 토큰 파싱 · /api/usage 품질/quota 필드.

실제 CLI 출력 실측 샘플(2026-07)을 fixture 로 쓴다: codex --json
token_count 이벤트, kimi 멀티콜 wire.jsonl, claude cache/cost 필드.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend import usage
from backend.executor.adapters import antigravity_cli, codex_cli, kimi_cli
from backend.executor.adapters.antigravity_cli import AntigravityCLIAdapter
from backend.executor.adapters.base import Adapter, AdapterResult
from backend.executor.adapters.claude_cli import ClaudeCLIAdapter
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.codex_cli import CodexCLIAdapter, _jsonl_tokens
from backend.executor.adapters.kimi_cli import KimiCLIAdapter, _wire_tokens

from _paths import REPO_ROOT


REGISTRY = REPO_ROOT / "registry"


def _proc(stdout="", stderr="", rc=0):
    return ProcResult(returncode=rc, stdout=stdout, stderr=stderr, duration=0.1)


def _fake_run(captured, *, stdout="", stderr="", rc=0, write_lastmsg=None):
    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        captured["args"] = list(args)
        if write_lastmsg is not None and "-o" in args:
            Path(args[args.index("-o") + 1]).write_text(write_lastmsg, encoding="utf-8")
        return ProcResult(rc, stdout, stderr, 0.1, False)
    return _run


# ── claude: cache/cost/num_turns 수거 ───────────────────────────────
def test_claude_cache_and_cost_capture():
    obj = {"result": "답", "session_id": "s1", "num_turns": 3, "total_cost_usd": 0.1234,
           "usage": {"input_tokens": 10, "output_tokens": 5,
                     "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 200}}
    res = ClaudeCLIAdapter({"id": "claude-code", "command": "claude"})._parse(
        _proc(stdout=json.dumps(obj)), None)
    assert res.ok and res.text == "답"
    # 의미 표준화(감사 [14]): input = 캐시 포함 총 입력(10+1200), cached = 그 부분집합
    # — codex/kimi 실보고 의미와 통일(안 더하면 claude 만 tokens_total 과소 표시)
    assert res.tokens == {"input": 1210, "output": 5, "cached": 1200, "requests": 3}
    assert res.cost_usd == 0.1234  # 비용은 CLI 자체 보고 그대로(pricing null 폴백)
    assert res.session_token == "s1"
    # usage/cost 없는 응답 — cached 0, cost None (구버전 호환)
    res2 = ClaudeCLIAdapter({"id": "claude-code", "command": "claude"})._parse(
        _proc(stdout=json.dumps({"result": "ok"})), None)
    assert res2.tokens["cached"] == 0 and res2.cost_usd is None


# ── codex: --json token_count 파싱 + rate_limits push 훅 ────────────
def _codex_event(total, *, ts="2026-07-17T13:07:27.600Z", rate_limits=None):
    payload = {"type": "token_count", "info": {"total_token_usage": total,
                                               "model_context_window": 258400}}
    if rate_limits is not None:
        payload["rate_limits"] = rate_limits
    return json.dumps({"timestamp": ts, "type": "event_msg", "payload": payload})


_CODEX_RL = {"limit_id": "codex", "limit_name": None,
             "primary": {"used_percent": 6.0, "window_minutes": 10080,
                         "resets_at": 1784814089},
             "secondary": None, "plan_type": "prolite", "rate_limit_reached_type": None}


def test_codex_jsonl_tokens_last_event_wins():
    stdout = "\n".join([
        json.dumps({"type": "event_msg", "payload": {"type": "agent_message", "message": "중간"}}),
        _codex_event({"input_tokens": 100, "cached_input_tokens": 50, "output_tokens": 10,
                      "total_tokens": 110}),
        "json 아닌 잡음 라인",
        _codex_event({"input_tokens": 300, "cached_input_tokens": 200, "output_tokens": 40,
                      "total_tokens": 340}, rate_limits=_CODEX_RL),
    ])
    tokens, rl = _jsonl_tokens(stdout)
    assert tokens == {"input": 300, "cached": 200, "output": 40, "total": 340}
    assert rl is not None and rl[0] == "2026-07-17T13:07:27.600Z"
    assert rl[1]["plan_type"] == "prolite"
    # token_count 없으면 ({}, None)
    assert _jsonl_tokens("그냥 텍스트") == ({}, None)


def test_codex_adapter_json_flag_and_push(tmp_path, monkeypatch):
    cap, pushed = {}, {}
    stdout = _codex_event(
        {"input_tokens": 300, "cached_input_tokens": 200, "output_tokens": 40,
         "total_tokens": 340}, rate_limits=_CODEX_RL) + "\n"
    monkeypatch.setattr(codex_cli, "run_cli",
                        _fake_run(cap, stdout=stdout, write_lastmsg="최종 답"))
    monkeypatch.setattr(codex_cli, "isolated_codex_home", lambda **k: tmp_path / "home")
    monkeypatch.setattr(usage, "update_codex_rate_limits",
                        lambda ts, rl: pushed.update({"ts": ts, "rl": rl}))
    res = asyncio.run(CodexCLIAdapter({"id": "codex", "command": "codex"}).call(
        "Q", {"id": "n"}, tmp_path, artifacts_dir=tmp_path))
    assert "--json" in cap["args"]
    assert res.ok and res.text == "최종 답"  # 답은 계속 -o 파일에서
    assert res.tokens == {"input": 300, "cached": 200, "output": 40, "total": 340}
    assert pushed["ts"] == "2026-07-17T13:07:27.600Z"
    assert pushed["rl"]["primary"]["used_percent"] == 6.0


def test_codex_adapter_regex_fallback(tmp_path, monkeypatch):
    cap = {}
    monkeypatch.setattr(codex_cli, "run_cli",
                        _fake_run(cap, stdout="…\ntokens used: 1,234\n", write_lastmsg="답"))
    monkeypatch.setattr(codex_cli, "isolated_codex_home", lambda **k: tmp_path / "home")
    res = asyncio.run(CodexCLIAdapter({"id": "codex", "command": "codex"}).call(
        "Q", {"id": "n"}, tmp_path, artifacts_dir=tmp_path))
    assert res.ok and res.tokens == {"total": 1234}


def test_codex_jsonl_turn_completed_sums():
    # 실 stdout 형(2026-07-20 실측): turn.completed 의 턴별 usage — 멀티턴 합산
    stdout = "\n".join([
        json.dumps({"type": "thread.started", "thread_id": "t"}),
        json.dumps({"type": "turn.completed", "usage": {
            "input_tokens": 14076, "cached_input_tokens": 9600,
            "output_tokens": 5, "reasoning_output_tokens": 0}}),
        json.dumps({"type": "turn.completed", "usage": {
            "input_tokens": 1000, "cached_input_tokens": 900,
            "output_tokens": 20, "reasoning_output_tokens": 3}}),
    ])
    tokens, rl = _jsonl_tokens(stdout)
    assert tokens == {"input": 15076, "cached": 10500, "output": 25,
                      "total": 15101, "requests": 2}
    assert rl is None  # rate_limits 는 stdout 에 없음(rollout 전용)


def test_codex_rollout_fallback_for_rate_limits(tmp_path, monkeypatch):
    # stdout 은 turn.completed 만 → 토큰은 stdout, rate_limits 는 격리홈 rollout 폴백
    home = tmp_path / "home"
    ro = home / "sessions" / "2026" / "07" / "20" / "rollout-x.jsonl"
    ro.parent.mkdir(parents=True)
    ro.write_text(_codex_event(
        {"input_tokens": 300, "cached_input_tokens": 200, "output_tokens": 40,
         "total_tokens": 340}, rate_limits=_CODEX_RL) + "\n", encoding="utf-8")
    cap, pushed = {}, {}
    stdout = json.dumps({"type": "turn.completed", "usage": {
        "input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 2}}) + "\n"
    monkeypatch.setattr(codex_cli, "run_cli", _fake_run(cap, stdout=stdout, write_lastmsg="답"))
    monkeypatch.setattr(codex_cli, "isolated_codex_home", lambda **k: home)
    monkeypatch.setattr(usage, "update_codex_rate_limits",
                        lambda ts, rl: pushed.update({"ts": ts, "rl": rl}))
    res = asyncio.run(CodexCLIAdapter({"id": "codex", "command": "codex"}).call(
        "Q", {"id": "n"}, tmp_path, artifacts_dir=tmp_path))
    assert res.ok
    assert res.tokens["input"] == 10 and res.tokens["requests"] == 1  # stdout 우선
    assert pushed["rl"]["primary"]["used_percent"] == 6.0  # rollout 폴백에서 push


# ── kimi: 멀티콜 usage.record 전부 합산 + 이전 세션 파일 제외 ───────
def _kimi_usage_record(inp: int, out: int, cache_read: int = 0, cache_create: int = 0,
                       ts_ms: float = 2_000.0) -> str:
    return json.dumps({"type": "usage.record", "time": ts_ms, "usageScope": "turn",
                       "usage": {"inputOther": inp, "output": out,
                                 "inputCacheRead": cache_read,
                                 "inputCacheCreation": cache_create}})


def _kimi_wire_path(root: Path, sid: str, agent: str = "main") -> Path:
    return root / "sessions" / "wd" / f"session_{sid}" / "agents" / agent / "wire.jsonl"


def test_kimi_wire_tokens_sums_multicall(tmp_path):
    wire = _kimi_wire_path(tmp_path, "sid")
    wire.parent.mkdir(parents=True)
    lines = [
        _kimi_usage_record(100, 10, cache_read=50, ts_ms=1_000.0),
        json.dumps({"role": "assistant", "content": "중간"}),
        _kimi_usage_record(200, 20, cache_create=30, ts_ms=2_000.0),
        _kimi_usage_record(1, 2, cache_read=3, cache_create=4, ts_ms=3_000.0),
    ]
    wire.write_text("\n".join(lines), encoding="utf-8")
    tk = _wire_tokens(tmp_path)
    assert tk == {"input": 388, "output": 32, "total": 420, "cached": 87, "requests": 3}


def test_kimi_wire_tokens_sums_subagent_wires(tmp_path):
    """서브에이전트를 쓰는 run 은 agents/<id>/wire.jsonl 이 여러 개 — 전부 합산."""
    main = _kimi_wire_path(tmp_path, "sid", "main")
    sub = _kimi_wire_path(tmp_path, "sid", "ag_sub1")
    for p, (i, o) in ((main, (100, 10)), (sub, (50, 5))):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_kimi_usage_record(i, o), encoding="utf-8")
    tk = _wire_tokens(tmp_path)
    assert tk == {"input": 150, "output": 15, "total": 165, "cached": 0, "requests": 2}


def test_kimi_wire_tokens_excludes_stale_sessions(tmp_path):
    old = _kimi_wire_path(tmp_path, "old")
    old.parent.mkdir(parents=True)
    old.write_text(_kimi_usage_record(999, 999, ts_ms=1_000.0), encoding="utf-8")
    past = time.time() - 100
    os.utime(old, (past, past))  # 이번 호출 이전의 세션 파일
    new = _kimi_wire_path(tmp_path, "new")
    new.parent.mkdir(parents=True)
    new.write_text(_kimi_usage_record(10, 5), encoding="utf-8")
    tk = _wire_tokens(tmp_path, started=time.time() - 5)
    assert tk == {"input": 10, "output": 5, "total": 15, "cached": 0, "requests": 1}


def test_kimi_call_isolates_sessions_per_call(tmp_path, monkeypatch):
    """감사 [12]: 공유 홈에 남은 직전 세션(1초 슬랙 통과분)을 이번 호출에 합산하지 않는다."""
    base = tmp_path / "kimi-code-home"
    stale = _kimi_wire_path(base, "prev")
    stale.parent.mkdir(parents=True)
    stale.write_text(_kimi_usage_record(999, 999, ts_ms=1_000.0), encoding="utf-8")  # mtime = 방금(1초 창 통과)
    monkeypatch.setattr(kimi_cli, "isolated_kimi_code_home", lambda **kw: base)

    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        wire = _kimi_wire_path(Path(env["KIMI_CODE_HOME"]), "this")
        wire.parent.mkdir(parents=True)
        wire.write_text(_kimi_usage_record(10, 5), encoding="utf-8")
        return ProcResult(0, json.dumps(
            {"role": "assistant", "content": [{"type": "text", "text": "PONG"}]}), "", 0.1, False)

    monkeypatch.setattr(kimi_cli, "run_cli", _run)
    res = asyncio.run(KimiCLIAdapter({"id": "kimi", "command": "kimi"}).call(
        "Q", {"id": "n"}, tmp_path))
    assert res.ok
    assert res.tokens == {"input": 10, "output": 5, "total": 15, "cached": 0, "requests": 1}
    # 세션 원장 보존 + 전용 홈 정리
    assert _kimi_wire_path(base, "this").is_file()
    assert not list(base.parent.glob("kimi-code-home-call-*"))


def test_kimi_concurrent_calls_do_not_cross_contaminate(tmp_path, monkeypatch):
    """감사 [12]: 병렬(앙상블/spawn) kimi 호출이 서로의 세션을 n배 계상하지 않는다."""
    base = tmp_path / "kimi-code-home"
    base.mkdir(parents=True)
    monkeypatch.setattr(kimi_cli, "isolated_kimi_code_home", lambda **kw: base)
    counter = {"n": 0}

    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        counter["n"] += 1
        k = counter["n"]
        wire = _kimi_wire_path(Path(env["KIMI_CODE_HOME"]), f"s{k}")
        wire.parent.mkdir(parents=True)
        wire.write_text(_kimi_usage_record(100 * k, k), encoding="utf-8")
        await asyncio.sleep(0.05)  # 두 호출이 확실히 겹치게
        return ProcResult(0, json.dumps(
            {"role": "assistant", "content": [{"type": "text", "text": f"R{k}"}]}), "", 0.1, False)

    monkeypatch.setattr(kimi_cli, "run_cli", _run)
    a = KimiCLIAdapter({"id": "kimi", "command": "kimi"})

    async def _both():
        return await asyncio.gather(a.call("Q1", {"id": "n1"}, tmp_path),
                                    a.call("Q2", {"id": "n2"}, tmp_path))

    r1, r2 = asyncio.run(_both())
    # 교차 오염이면 각 호출이 두 세션을 다 합산해 300/300 이 된다
    assert sorted([r1.tokens["input"], r2.tokens["input"]]) == [100, 200]
    assert _kimi_wire_path(base, "s1").is_file()
    assert _kimi_wire_path(base, "s2").is_file()


# ── antigravity: 토큰 실측 불가 표시 ────────────────────────────────
def test_antigravity_tokens_estimated(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    cap = {}

    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        cap["args"] = list(args)
        return ProcResult(0, "PONG", "", 0.1, False)

    monkeypatch.setattr(antigravity_cli, "run_cli", _run)
    res = asyncio.run(AntigravityCLIAdapter({"id": "antigravity", "command": "agy"}).call(
        "Q", {"id": "n"}, tmp_path))
    assert res.ok and res.tokens == {}
    assert res.tokens_estimated is True


# ── graph_runner 기록: tokens_estimated 영속 + 어댑터 비용 폴백 ─────
def _solo_struct():
    return {"meta": {"id": "t", "name": "t", "status": "draft"},
            "graph": {"nodes": [{"id": "solo", "model": {"id": "m"}, "role_prompt": "r"}],
                      "edges": [], "final_output": "solo"}, "policy": {}}


def _run_with(tmp_path, result, models):
    from backend.executor.team_runner import TeamRunner

    class A(Adapter):
        async def call(self, prompt, node_spec, ws, **kw):
            return result

    r = TeamRunner(_solo_struct(), "q", registry_dir=REGISTRY, runs_root=tmp_path,
                    adapter_factory=lambda e: A(e), models=models)
    return asyncio.run(r.run())


def test_record_estimated_flag_and_adapter_cost_is_a_note_not_the_cost(tmp_path):
    models = [{"id": "m", "interface": "cli", "command": "claude", "pricing": None}]
    run = _run_with(tmp_path, AdapterResult(
        text="답", duration=0.1, tokens={}, tokens_estimated=True, cost_usd=0.5), models)
    rec = run["node_executions"][0]
    assert rec["tokens_estimated"] is True
    assert rec["cost_usd"] is None  # 단가표 없음 → 모름. 어댑터가 보고한 비용은 비용이 아니다(리뷰 1회차 P1-3)
    assert rec["reported_cost_usd"] == 0.5  # 진단 칸에만 남는다
    assert run["totals"]["cost_usd"] == 0


def test_record_pricing_beats_adapter_cost(tmp_path):
    models = [{"id": "m", "interface": "cli", "command": "claude",
               "pricing": {"input_per_mtok": 1.0, "output_per_mtok": 2.0}}]
    run = _run_with(tmp_path, AdapterResult(
        text="답", duration=0.1, tokens={"input": 1_000_000, "output": 0}, cost_usd=0.5), models)
    rec = run["node_executions"][0]
    assert rec["tokens_estimated"] is False
    assert rec["cost_usd"] == 1.0  # 단가표 × 토큰이 비용이다
    assert rec["reported_cost_usd"] == 0.5  # 어댑터 보고값은 진단 칸 - 비용을 바꾸지 않는다


# ── usage: 프로바이더 품질(quality) 필드 ────────────────────────────
def test_provider_quality_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "_claude_creds_path", lambda: tmp_path / "없음.json")
    assert usage.claude_usage(force=True)["quality"] == "measured"

    monkeypatch.setattr(usage, "_codex_session_roots", lambda: [tmp_path / "빈곳"])
    monkeypatch.setattr(usage, "_codex_pushed", None)
    cx = usage.codex_usage(force=True)
    assert cx["quality"] == "measured" and cx["fresh"] is False

    monkeypatch.setattr(usage, "_kimi_wire_paths", lambda: [])
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: tmp_path / "없음.json")  # D44 계정 쿼터 격리
    ki = usage.kimi_usage(force=True)
    assert ki["quality"] == "measured" and ki["quota_known"] is False

    monkeypatch.setattr(usage, "_grok_log_paths", lambda: [])
    gr = usage.grok_usage(force=True)
    assert gr["quality"] == "measured" and gr["quota_known"] is False

    monkeypatch.setattr(usage, "_agy_history_paths", lambda: [])
    monkeypatch.setattr(usage, "antigravity_account", lambda: {"status": "no_data"})
    assert usage.antigravity_usage(force=True)["quality"] == "estimated"


# ── usage: codex rate_limits push 훅 vs 파일 스캔 최신성 ────────────
def test_codex_push_hook_beats_stale_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(usage, "_codex_session_roots", lambda: [tmp_path / "빈곳"])
    monkeypatch.setattr(usage, "_codex_pushed", None)
    now_iso = datetime.now(timezone.utc).isoformat()
    usage.update_codex_rate_limits(now_iso, _CODEX_RL)
    out = usage.codex_usage(force=True)
    assert out["status"] == "ok" and out["plan"] == "prolite"
    assert out["as_of"] == now_iso
    assert out["fresh"] is True and out["stale_seconds"] < 3600
    assert out["windows"][0]["percent"] == 6.0
    # 더 오래된 push 는 기존 캐시를 덮지 않는다
    usage.update_codex_rate_limits("2000-01-01T00:00:00+00:00", {"plan_type": "old"})
    assert usage.codex_usage(force=True)["plan"] == "prolite"


def test_codex_scan_beats_stale_push(tmp_path, monkeypatch):
    d = tmp_path / "sessions" / "2026" / "07" / "20"
    d.mkdir(parents=True)
    file_ts = datetime.now(timezone.utc).isoformat()
    (d / "rollout-new.jsonl").write_text(json.dumps({
        "timestamp": file_ts, "type": "event_msg",
        "payload": {"type": "token_count", "rate_limits": {
            "primary": {"used_percent": 9.0, "window_minutes": 10080, "resets_at": 1784814089},
            "plan_type": "scan"}},
    }) + "\n", encoding="utf-8")
    monkeypatch.setattr(usage, "_codex_session_roots", lambda: [tmp_path / "sessions"])
    monkeypatch.setattr(usage, "_codex_pushed", None)
    usage.update_codex_rate_limits("2000-01-01T00:00:00+00:00", {"plan_type": "push"})
    out = usage.codex_usage(force=True)
    assert out["plan"] == "scan" and out["as_of"] == file_ts


# ── usage: 사용자 설정 quota → % 파생 ───────────────────────────────
def test_quota_config_percent_derivation(tmp_path, monkeypatch):
    quotas = tmp_path / "usage_quotas.json"
    quotas.write_text(json.dumps({"kimi": {"weekly_tokens": 1000},
                                  "grok": {"daily_tokens": 1000}}), encoding="utf-8")
    monkeypatch.setattr(usage, "_quotas_path", lambda: quotas)

    # grok: 오늘 1260 토큰 / 일일 1000 = 126.0%
    log = tmp_path / "unified.jsonl"
    now_iso = usage._now_iso()
    log.write_text(json.dumps({"ts": now_iso, "msg": "shell.turn.inference_done",
                               "ctx": {"prompt_tokens": 1200, "completion_tokens": 60}}),
                   encoding="utf-8")
    monkeypatch.setattr(usage, "_grok_log_paths", lambda: [log])
    gr = usage.grok_usage(force=True)
    assert gr["quota_known"] is True and gr["quality"] == "derived"
    assert gr["quota"] == {"daily_tokens": 1000.0}
    assert gr["percent"] == 126.0

    # kimi: 주간 창(오늘 300 + 3일 전 200) / 주간 1000 = 50.0%
    wire = tmp_path / "wire.jsonl"
    now = time.time()
    wire.write_text("\n".join([
        json.dumps({"timestamp": now, "message": {"type": "StatusUpdate", "payload": {
            "token_usage": {"input_other": 250, "output": 50}}}}),
        json.dumps({"timestamp": now - 3 * 86400, "message": {"type": "StatusUpdate",
            "payload": {"token_usage": {"input_other": 150, "output": 50}}}}),
        json.dumps({"timestamp": now - 30 * 86400, "message": {"type": "StatusUpdate",
            "payload": {"token_usage": {"input_other": 999, "output": 999}}}}),  # 주간 밖
    ]), encoding="utf-8")
    monkeypatch.setattr(usage, "_kimi_wire_paths", lambda: [wire])
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: tmp_path / "없음.json")  # D44 계정 쿼터 격리
    ki = usage.kimi_usage(force=True)
    assert ki["tokens_today"]["total"] == 300
    assert ki["tokens_week"]["total"] == 500
    assert ki["quota_known"] is True and ki["quality"] == "derived"
    assert ki["percent"] == 50.0


def test_quota_config_absent_or_null(tmp_path, monkeypatch):
    """파일 부재/null 값 = quota 없음 — % 미표시(measured 유지)."""
    monkeypatch.setattr(usage, "_quotas_path", lambda: tmp_path / "없음.json")
    log = tmp_path / "unified.jsonl"
    log.write_text(json.dumps({"ts": usage._now_iso(), "msg": "shell.turn.inference_done",
                               "ctx": {"prompt_tokens": 10, "completion_tokens": 1}}),
                   encoding="utf-8")
    monkeypatch.setattr(usage, "_grok_log_paths", lambda: [log])
    gr = usage.grok_usage(force=True)
    assert gr["quota_known"] is False and gr["quality"] == "measured"
    assert "percent" not in gr

    quotas = tmp_path / "usage_quotas.json"
    quotas.write_text(json.dumps({"grok": {"daily_tokens": None}}), encoding="utf-8")
    monkeypatch.setattr(usage, "_quotas_path", lambda: quotas)
    gr2 = usage.grok_usage(force=True)
    assert gr2["quota_known"] is False and "percent" not in gr2
