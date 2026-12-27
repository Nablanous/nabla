"""신규 CLI 모델(kimi·grok·antigravity) 어댑터·가용성·발견·사용량 검증.

실제 서브프로세스는 띄우지 않는다 — 각 어댑터 네임스페이스의 run_cli 를 monkeypatch 해
헤드리스 출력을 주입하고 파싱/플래그 배선/토큰 수거를 검증한다. 격리 dir 은 NABLA_CLI_HOME
을 tmp 로 돌려 실홈을 건드리지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from backend import availability, model_discovery, usage
from backend.executor.adapters import build_adapter
from backend.executor.adapters import antigravity_cli, grok_cli, kimi_cli
from backend.executor.adapters.antigravity_cli import AntigravityCLIAdapter, _strip_done
from backend.executor.adapters.cli_common import ProcResult, preamble_prompt
from backend.executor.adapters.grok_cli import GrokCLIAdapter
from backend.executor.adapters.kimi_cli import KimiCLIAdapter, _extract_text, _wire_tokens

from _paths import REPO_ROOT


KIMI_ENTRY = {"id": "kimi", "interface": "cli", "command": "kimi",
              "cli_model": "kimi-code/kimi-for-coding", "supports_session": False}
GROK_ENTRY = {"id": "grok-cli", "interface": "cli", "command": "grok",
              "cli_model": "grok-4.5", "supports_session": False}
AGY_ENTRY = {"id": "antigravity", "interface": "cli", "command": "agy",
             "supports_session": False}


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    """격리 홈을 tmp 로 — 실홈 오염 방지 + 가용성 캐시 초기화."""
    monkeypatch.setenv("NABLA_CLI_HOME", str(tmp_path / "cli-home"))
    availability.clear_cache()
    model_discovery.clear_cache()
    yield
    availability.clear_cache()
    model_discovery.clear_cache()


def _fake_run(captured, *, stdout="", stderr="", rc=0, timed_out=False):
    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        captured["args"] = list(args)
        captured["env"] = dict(env)
        captured["cwd"] = str(cwd)
        captured["timeout"] = timeout
        return ProcResult(rc, stdout, stderr, 0.1, timed_out)
    return _run


# ── 팩토리 dispatch ─────────────────────────────────────────────────
def test_factory_dispatches_new_cli():
    assert isinstance(build_adapter(KIMI_ENTRY), KimiCLIAdapter)
    assert isinstance(build_adapter(GROK_ENTRY), GrokCLIAdapter)
    assert isinstance(build_adapter(AGY_ENTRY), AntigravityCLIAdapter)


# ── grok 어댑터 ─────────────────────────────────────────────────────
def test_grok_parse_and_tokens(monkeypatch, tmp_path):
    cap = {}
    payload = {"text": "답이다.", "sessionId": "s1",
               "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}}
    monkeypatch.setattr(grok_cli, "run_cli", _fake_run(cap, stdout=json.dumps(payload)))
    ad = GrokCLIAdapter(GROK_ENTRY)
    res = asyncio.run(ad.call("풀어라", {"id": "n"}, tmp_path))
    assert res.ok and res.text == "답이다."
    assert res.tokens == {"input": 100, "output": 20, "total": 120}
    assert res.session_token == "s1"
    assert cap["args"][0] == "grok"
    assert "--output-format" in cap["args"] and "json" in cap["args"]
    assert cap["env"]["GROK_HOME"].endswith("grok-home") or "grok-home" in cap["env"]["GROK_HOME"]
    # .env API 키 미상속(clean_env)
    assert "XAI_API_KEY" not in cap["env"]


def test_grok_flags_plan_effort_submodel_preamble(monkeypatch, tmp_path):
    cap = {}
    monkeypatch.setattr(grok_cli, "run_cli",
                        _fake_run(cap, stdout=json.dumps({"text": "x", "usage": {}})))
    ad = GrokCLIAdapter(GROK_ENTRY)
    node = {"id": "n", "model": {"submodel": "grok-4.5"}, "effort": "high"}
    asyncio.run(ad.call("USERPROMPT", node, tmp_path,
                        permission="plan", system_prompt="SYS", context_md="ROLE"))
    a = cap["args"]
    assert a[a.index("--permission-mode") + 1] == "plan"
    assert a[a.index("--reasoning-effort") + 1] == "high"
    assert a[a.index("-m") + 1] == "grok-4.5"
    assert "--no-memory" in a
    # 프리앰블: system + context 가 사용자 프롬프트 앞에 붙음
    p = a[a.index("-p") + 1]
    assert p == "SYS\n\nROLE\n\nUSERPROMPT"


def test_grok_error_on_non_json(monkeypatch, tmp_path):
    cap = {}
    monkeypatch.setattr(grok_cli, "run_cli",
                        _fake_run(cap, stdout="not json", stderr="boom", rc=1))
    res = asyncio.run(GrokCLIAdapter(GROK_ENTRY).call("q", {"id": "n"}, tmp_path))
    assert not res.ok and res.error


# ── kimi 어댑터 ─────────────────────────────────────────────────────
def test_kimi_extract_text_skips_think():
    stdout = "\n".join([
        json.dumps({"role": "assistant", "content": [
            {"type": "think", "think": "숙고"}, {"type": "text", "text": "PONG"}]}),
    ])
    assert _extract_text(stdout) == "PONG"
    # 도구 사용으로 assistant 메시지 여럿이면 마지막 비어있지 않은 text 가 최종 답
    multi = "\n".join([
        json.dumps({"role": "assistant", "content": [{"type": "text", "text": "중간"}]}),
        json.dumps({"role": "tool", "content": "결과"}),
        json.dumps({"role": "assistant", "content": [{"type": "text", "text": "최종"}]}),
    ])
    assert _extract_text(multi) == "최종"


def _kimi_usage_record(inp: int, out: int, cache_read: int = 0, cache_create: int = 0,
                       ts_ms: float = 2_000.0) -> str:
    return json.dumps({"type": "usage.record", "time": ts_ms, "usageScope": "turn",
                       "usage": {"inputOther": inp, "output": out,
                                 "inputCacheRead": cache_read,
                                 "inputCacheCreation": cache_create}})


def test_kimi_wire_tokens(tmp_path):
    wire = tmp_path / "sessions" / "wd" / "session_s" / "agents" / "main" / "wire.jsonl"
    wire.parent.mkdir(parents=True)
    wire.write_text(_kimi_usage_record(4200, 113, cache_read=9216), encoding="utf-8")
    tk = _wire_tokens(tmp_path)
    assert tk == {"input": 4200 + 9216, "output": 113, "total": 4200 + 9216 + 113,
                  "cached": 9216, "requests": 1}
    # wire 없으면 빈 dict
    assert _wire_tokens(tmp_path / "empty") == {}


def test_kimi_wire_tokens_never_raises_on_bad_telemetry(tmp_path):
    """비정수 usage(문자열/리스트)에도 int() 예외가 새지 않고 빈 dict — 정상 답 보호."""
    wire = tmp_path / "sessions" / "wd" / "session_s" / "agents" / "main" / "wire.jsonl"
    wire.parent.mkdir(parents=True)
    wire.write_text(json.dumps({"type": "usage.record", "time": 2.0, "usage": {
        "inputOther": "1.5e2", "output": ["nope"], "inputCacheRead": None}}), encoding="utf-8")
    assert _wire_tokens(tmp_path) == {}


def test_kimi_adapter_full(monkeypatch, tmp_path):
    # base 홈에 남은 이전 세션(999 토큰) — 이번 호출에 합산되면 안 된다(감사 [12])
    base = tmp_path / "home"
    stale = base / "sessions" / "wd" / "session_prev" / "agents" / "main" / "wire.jsonl"
    stale.parent.mkdir(parents=True)
    stale.write_text(_kimi_usage_record(999, 999, ts_ms=1_000.0), encoding="utf-8")
    monkeypatch.setattr(kimi_cli, "isolated_kimi_code_home", lambda **kw: base)
    cap = {}
    stdout = json.dumps({"role": "assistant", "content": [{"type": "text", "text": "PONG"}]})

    async def _run(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        cap["args"] = list(args)
        cap["env"] = dict(env)
        # 실 CLI 동작 모사 — 이번 호출의 세션 wire 를 KIMI_CODE_HOME(호출별 전용 홈)에 남긴다
        wire = (Path(env["KIMI_CODE_HOME"]) / "sessions" / "wd" / "session_s"
                / "agents" / "main" / "wire.jsonl")
        wire.parent.mkdir(parents=True)
        wire.write_text(_kimi_usage_record(10, 5), encoding="utf-8")
        return ProcResult(0, stdout, "", 0.1, False)

    monkeypatch.setattr(kimi_cli, "run_cli", _run)
    node = {"id": "n", "model": {"submodel": "kimi-code/k3"}, "effort": "max"}
    res = asyncio.run(KimiCLIAdapter(KIMI_ENTRY).call("Q", node, tmp_path,
                                                      permission="plan", system_prompt="S"))
    assert res.ok and res.text == "PONG"
    # 이전 세션(999) 미합산 — 이번 호출 분만(감사 [12] 호출별 세션 격리)
    assert res.tokens == {"input": 10, "output": 5, "total": 15, "cached": 0, "requests": 1}
    a = cap["args"]
    assert a[a.index("-m") + 1] == "kimi-code/k3"
    # 신형 CLI 는 -p + --plan 을 기동 거부 — plan flag 미전달(soft plan)
    assert "--plan" not in a and "--print" not in a
    assert a[a.index("--output-format") + 1] == "stream-json"
    # 노드 effort → KIMI_MODEL_THINKING_EFFORT env(K3 low|high|max)
    assert cap["env"]["KIMI_MODEL_THINKING_EFFORT"] == "max"
    # KIMI_CODE_HOME = base 가 아닌 호출별 전용 홈(base 이름 + '-call-' 접미)
    call_home = Path(cap["env"]["KIMI_CODE_HOME"])
    assert call_home != base and call_home.name.startswith("home-call-")
    assert a[a.index("-p") + 1] == "S\n\nQ"
    # 세션 원장 보존: 이번 세션은 base/sessions 로 이동(usage.kimi_usage 스캔 대상),
    # 호출별 전용 홈은 정리된다
    assert (base / "sessions" / "wd" / "session_s" / "agents" / "main" / "wire.jsonl").is_file()
    assert not call_home.exists()


# ── antigravity 어댑터 ──────────────────────────────────────────────
def test_antigravity_strip_done():
    assert _strip_done("PONG\n\n[DONE]") == "PONG"
    assert _strip_done("여러\n줄\n[DONE]\n") == "여러\n줄"
    assert _strip_done("깨끗함") == "깨끗함"


def test_antigravity_adapter(monkeypatch, tmp_path):
    cap = {}
    monkeypatch.setattr(antigravity_cli, "run_cli", _fake_run(cap, stdout="PONG\n[DONE]"))
    node = {"id": "n", "model": {"submodel": "Gemini 3.5 Flash (Low)"}}
    res = asyncio.run(AntigravityCLIAdapter(AGY_ENTRY).call("Q", node, tmp_path,
                                                            permission="plan", system_prompt="S"))
    assert res.ok and res.text == "PONG"  # [DONE] 스트립
    assert res.tokens == {}  # headless 토큰 미제공
    a = cap["args"]
    assert "--dangerously-skip-permissions" in a
    assert a[a.index("--mode") + 1] == "plan"
    assert a[a.index("--model") + 1] == "Gemini 3.5 Flash (Low)"
    assert a[a.index("-p") + 1] == "S\n\nQ"
    # --add-dir 로 노드 워크스페이스를 스코프에 넣어야 실제 파일 작업이 cwd 에 남는다(실측)
    assert a[a.index("--add-dir") + 1] == str(tmp_path.resolve())


def test_antigravity_timeout(monkeypatch, tmp_path):
    cap = {}
    monkeypatch.setattr(antigravity_cli, "run_cli", _fake_run(cap, timed_out=True))
    res = asyncio.run(AntigravityCLIAdapter(AGY_ENTRY).call("Q", {"id": "n"}, tmp_path))
    assert not res.ok and res.error == "timeout"


# ── 프리앰블 헬퍼 ───────────────────────────────────────────────────
def test_preamble_prompt():
    assert preamble_prompt("P") == "P"
    assert preamble_prompt("P", "S") == "S\n\nP"
    assert preamble_prompt("P", "S", "C") == "S\n\nC\n\nP"
    assert preamble_prompt("P", None, "C") == "C\n\nP"


# ── 가용성: 신규 CLI 커맨드 ─────────────────────────────────────────
@pytest.mark.parametrize("cmd", ["kimi-cli", "kimi", "grok", "agy"])
def test_availability_new_cli(monkeypatch, tmp_path, cmd):
    # 어댑터 구현 여부의 단일 출처는 adapters.adapter_target(D62) — 목록 상수는 없앴다
    from backend.executor.adapters import adapter_target

    assert adapter_target({"interface": "cli", "command": cmd}) is not None
    auth = tmp_path / "auth.json"
    entry = {"id": cmd, "interface": "cli", "command": cmd, "auth_file": str(auth)}
    monkeypatch.setattr("backend.harness_catalog.shutil.which", lambda c: None)
    ok, reason = availability.check_availability(entry)
    assert not ok and "not installed" in reason

    availability.clear_cache()
    monkeypatch.setattr("backend.harness_catalog.shutil.which", lambda c: f"/usr/bin/{c}")
    ok, reason = availability.check_availability(entry)
    assert not ok and "Auth required" in reason  # auth 파일 부재

    availability.clear_cache()
    auth.write_text("{}")
    ok, _ = availability.check_availability(entry)
    assert ok


# ── grok 동적 모델 발견 ─────────────────────────────────────────────
def test_discover_grok(monkeypatch, tmp_path):
    cache = tmp_path / "models_cache.json"
    cache.write_text(json.dumps({
        "fetched_at": "2026-07-19T08:00:00Z",
        "models": {
            "grok-4.5": {"info": {"id": "grok-4.5", "name": "Grok 4.5", "hidden": False,
                "reasoning_efforts": [{"value": "high"}, {"value": "medium"}, {"value": "low"}]}},
            "grok-hidden": {"info": {"id": "grok-hidden", "name": "Hidden", "hidden": True}},
        }}), encoding="utf-8")
    monkeypatch.setattr(model_discovery, "_grok_cache_paths", lambda: [cache])
    model_discovery.clear_cache()
    disc = model_discovery.discover_grok()
    assert disc["submodels"] == ["grok-4.5"]  # hidden 제외
    assert disc["labels"] == {"grok-4.5": "Grok 4.5"}
    assert disc["efforts"] == {"grok-4.5": ["high", "medium", "low"]}

    # apply_discovery 병합: registry efforts 와 합집합 → 표준 순서
    merged = model_discovery.apply_discovery([dict(GROK_ENTRY,
        submodels=["grok-4.5"], efforts=["low", "medium", "high"])])[0]
    assert merged["submodel_labels"] == {"grok-4.5": "Grok 4.5"}
    assert merged["submodel_efforts"]["grok-4.5"] == ["low", "medium", "high"]


# ── 사용량: 로그 기반 추정 ──────────────────────────────────────────
def test_grok_usage(monkeypatch, tmp_path):
    log = tmp_path / "unified.jsonl"
    now_iso = usage._now_iso()
    log.write_text("\n".join([
        json.dumps({"ts": now_iso, "msg": "shell.turn.inference_done",
                    "ctx": {"prompt_tokens": 1000, "completion_tokens": 50}}),
        json.dumps({"ts": now_iso, "msg": "shell.turn.inference_done",
                    "ctx": {"prompt_tokens": 200, "completion_tokens": 10}}),
        json.dumps({"ts": "2000-01-01T00:00:00Z", "msg": "shell.turn.inference_done",
                    "ctx": {"prompt_tokens": 999, "completion_tokens": 999}}),  # 오늘 아님
        json.dumps({"ts": now_iso, "msg": "other"}),  # inference 아님
    ]), encoding="utf-8")
    monkeypatch.setattr(usage, "_grok_log_paths", lambda: [log])
    r = usage.grok_usage()
    assert r["status"] == "ok" and r["estimate"] is True
    assert r["requests_today"] == 2
    assert r["tokens_today"] == {"input": 1200, "output": 60, "total": 1260}


def test_kimi_usage(monkeypatch, tmp_path):
    wire = tmp_path / "wire.jsonl"
    now = time.time()
    wire.write_text("\n".join([
        json.dumps({"timestamp": now, "message": {"type": "StatusUpdate", "payload": {
            "token_usage": {"input_other": 100, "output": 20,
                            "input_cache_read": 50, "input_cache_creation": 0}}}}),
        json.dumps({"timestamp": 0.0, "message": {"type": "StatusUpdate", "payload": {
            "token_usage": {"input_other": 9, "output": 9}}}}),  # 오늘 아님
    ]), encoding="utf-8")
    monkeypatch.setattr(usage, "_kimi_wire_paths", lambda: [wire])
    monkeypatch.setattr(usage, "_kimi_creds_path", lambda: tmp_path / "없음.json")  # D44 계정 쿼터 격리
    r = usage.kimi_usage()
    assert r["status"] == "ok" and r["requests_today"] == 1
    assert r["tokens_today"] == {"input": 150, "output": 20, "total": 170}


def test_antigravity_usage(monkeypatch, tmp_path):
    monkeypatch.setattr(usage, "antigravity_account", lambda: {"status": "no_data"})
    hist = tmp_path / "history.jsonl"
    now_ms = int(time.time() * 1000)
    hist.write_text("\n".join([
        json.dumps({"display": "q1", "timestamp": now_ms, "workspace": "/x"}),
        json.dumps({"display": "q2", "timestamp": now_ms - 1000, "workspace": "/x"}),
        json.dumps({"display": "old", "timestamp": 946684800000, "workspace": "/x"}),  # 2000년
    ]), encoding="utf-8")
    monkeypatch.setattr(usage, "_agy_history_paths", lambda: [hist])
    r = usage.antigravity_usage()
    assert r["status"] == "ok" and r["requests_today"] == 2


def test_plan_mode_single_native_orchestration_instruction(tmp_path):
    """계획 모드 정책: 단일 모델(1노드)=네이티브 flag 전달, 오케스트레이션(2+노드)=네이티브
    미사용 + [계획 모드] 프롬프트 지시로 통일(사용자 결정). 두 경우 모두 지시는 주입된다."""
    from backend.executor.adapters.base import Adapter, AdapterResult
    from backend.executor.team_runner import TeamRunner

    REG = REPO_ROOT / "registry"
    seen: list = []

    class Rec(Adapter):
        async def call(self, prompt, node_spec, ws, *, permission="full", **kw):
            seen.append((node_spec.get("id"), permission == "plan", "[계획 모드]" in prompt))
            return AdapterResult(text="계획", duration=0.0, ok=True, tokens={})

    def struct(nodes, edges, final):
        return {"meta": {"id": "t", "name": "t", "status": "draft"},
                "graph": {"nodes": nodes, "edges": edges, "final_output": final}, "policy": {}}

    models = [{"id": "m", "interface": "cli", "command": "claude", "pricing": None}]

    def go(s):
        seen.clear()
        r = TeamRunner(s, "q", registry_dir=REG, runs_root=tmp_path,
                        adapter_factory=lambda e: Rec(e), models=models, permission="plan")
        asyncio.run(r.run())
        return list(seen)

    solo = go(struct([{"id": "solo", "model": {"id": "m"}, "role_prompt": "r"}], [], "solo"))
    assert solo == [("solo", True, True)]  # 단일 = 네이티브 plan flag + 지시

    orch = go(struct([{"id": "a", "model": {"id": "m"}, "role_prompt": "r"},
                      {"id": "b", "model": {"id": "m"}, "role_prompt": "r"}],
                     [{"from": "a", "to": "b"}], "b"))
    assert len(orch) == 2
    assert all(pm is False and instr for (_, pm, instr) in orch)  # 오케스트=네이티브X, 지시O


def test_usage_never_raises(monkeypatch):
    """경로 헬퍼가 터져도 예외를 밖으로 던지지 않는다(모듈 계약)."""
    def _boom():
        raise RuntimeError("disk")
    for name in ("_grok_log_paths", "_kimi_wire_paths", "_agy_history_paths"):
        monkeypatch.setattr(usage, name, _boom)
    assert usage.grok_usage()["status"] == "error"
    assert usage.kimi_usage()["status"] == "error"
    assert usage.antigravity_usage()["status"] == "error"
