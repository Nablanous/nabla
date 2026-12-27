"""노드별 추론 강도(effort) — 스키마 허용 + 어댑터 3종 전달 검증."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from backend.executor.adapters import claude_cli, codex_cli
from backend.executor.adapters.cli_common import ProcResult
from backend.executor.adapters.openai_compat import OpenAICompatAdapter
from backend.schema.validator import validate_structure

from _paths import REPO_ROOT


REGISTRY = REPO_ROOT / "registry"


def test_schema_accepts_effort():
    struct = {
        "meta": {"id": "e1", "name": "e1", "status": "draft"},
        "graph": {"nodes": [{"id": "a", "model": {"id": "claude-code"}, "role_prompt": "x",
                             "effort": "high"}],
                  "edges": [], "final_output": "a"},
        "policy": {},
    }
    res = validate_structure(struct, registry_dir=REGISTRY)
    assert res.valid, res.errors
    # 지원 값·이름은 모델마다 다르다(D29 후속: gpt-5.6=none~max, claude=low~max) —
    # 스키마는 형태(문자열·20자 이하)만 보고, 지원 여부는 실행 요청 시점(400)에 판정
    struct["graph"]["nodes"][0]["effort"] = "xhigh"
    assert validate_structure(struct, registry_dir=REGISTRY).valid
    struct["graph"]["nodes"][0]["effort"] = "너무긴값" * 10
    assert not validate_structure(struct, registry_dir=REGISTRY).valid


def _fake_run_cli(captured, *, write_lastmsg=False):
    async def fake(args, *, cwd, env, input_text=None, timeout=300.0, **_kw):
        captured.append(list(args))
        if write_lastmsg and "-o" in args:
            Path(args[args.index("-o") + 1]).write_text("ok", encoding="utf-8")
        return ProcResult(returncode=0, stdout=json.dumps({"result": "ok"}), stderr="",
                          duration=0.01, timed_out=False)
    return fake


def test_claude_cli_passes_effort(tmp_path, monkeypatch):
    captured: list = []
    monkeypatch.setattr(claude_cli, "run_cli", _fake_run_cli(captured))
    monkeypatch.setattr(claude_cli, "isolated_claude_config", lambda **k: tmp_path / "cfg")
    monkeypatch.setattr("backend.executor.adapters.isolation.isolated_claude_home", lambda: tmp_path / "home")
    a = claude_cli.ClaudeCLIAdapter({"id": "claude-code", "command": "claude"})
    spec = {"id": "n", "model": {"id": "claude-code"}, "effort": "high"}
    asyncio.run(a.call("p", spec, tmp_path))
    assert ["--effort", "high"] == [x for x in captured[0] if x in ("--effort", "high")]
    captured.clear()
    asyncio.run(a.call("p", {"id": "n", "model": {"id": "claude-code"}}, tmp_path))
    assert "--effort" not in captured[0]  # 미설정 = 플래그 없음(모델 기본)


def test_codex_cli_passes_effort(tmp_path, monkeypatch):
    captured: list = []
    monkeypatch.setattr(codex_cli, "run_cli", _fake_run_cli(captured, write_lastmsg=True))
    monkeypatch.setattr(codex_cli, "isolated_codex_home", lambda **k: tmp_path / "home")
    a = codex_cli.CodexCLIAdapter({"id": "codex", "command": "codex", "cli_model": "gpt-5.5"})
    spec = {"id": "n", "model": {"id": "codex"}, "effort": "low"}
    asyncio.run(a.call("p", spec, tmp_path, artifacts_dir=tmp_path))
    assert "model_reasoning_effort=low" in captured[0]
    captured.clear()
    asyncio.run(a.call("p", {"id": "n", "model": {"id": "codex"}}, tmp_path, artifacts_dir=tmp_path))
    assert not any("model_reasoning_effort" in x for x in captured[0])


def _compat_entry(provider):
    return {"id": f"{provider}-t", "provider": provider, "interface": "api",
            "api": {"format": "openai_compat", "base_url": "http://t", "api_key_env": None,
                    "model": "m"}}


def _call_compat(provider, effort):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "ok"}}], "usage": {}})

    a = OpenAICompatAdapter(_compat_entry(provider), transport=httpx.MockTransport(handler))
    spec = {"id": "n", "model": {"id": "x"}, **({"effort": effort} if effort else {})}
    asyncio.run(a.call("p", spec, Path("/tmp")))
    return seen


def test_openai_compat_effort_allowlist():
    assert _call_compat("openai", "high").get("reasoning_effort") == "high"
    assert _call_compat("xai", "medium").get("reasoning_effort") == "medium"
    # deepseek: 2026-08-03 실측으로 지원 확인 후 허용 목록 편입(서버가 enum 을 직접 알려줌)
    assert _call_compat("deepseek", "high").get("reasoning_effort") == "high"
    # 모르는 프로바이더엔 여전히 안 보냄(unknown param 400 사고 방지)
    assert "reasoning_effort" not in _call_compat("ollama", "high")
    assert "reasoning_effort" not in _call_compat("openai", None)
