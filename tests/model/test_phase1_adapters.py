"""Phase 1 검증: openai_compat API 어댑터 · 가용성 자동 감지 · 비용/routing 영속화."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from backend import availability
from backend.executor.adapters import build_adapter
from backend.executor.adapters.mock import MockAdapter
from backend.executor.adapters.openai_compat import OpenAICompatAdapter
from backend.executor.team_runner import TeamRunner

from _paths import REPO_ROOT


ROOT = REPO_ROOT
REGISTRY = ROOT / "registry"

DEEPSEEK_ENTRY = {
    "id": "deepseek-api",
    "interface": "api",
    "api": {
        "format": "openai_compat",
        "base_url": "https://api.deepseek.com/v1",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model": "deepseek-v4-flash",
    },
    "pricing": {"input_per_mtok": 0.27, "output_per_mtok": 1.1},
    "supports_session": False,
}


def _transport(handler):
    return httpx.MockTransport(handler)


def _ok_response(content="답이다.", prompt_tokens=100, completion_tokens=50):
    return httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    })


# ── openai_compat 어댑터 계약 ────────────────────────────────────────
def test_openai_compat_success(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return _ok_response()

    ad = OpenAICompatAdapter(DEEPSEEK_ENTRY, transport=_transport(handler))
    res = asyncio.run(ad.call("문제를 풀어라", {"id": "n", "output_contract": "prose"}, tmp_path))
    assert res.ok and res.text == "답이다."
    assert res.tokens == {"input": 100, "output": 50}
    assert seen["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-test"
    assert seen["body"]["model"] == "deepseek-v4-flash"
    assert "response_format" not in seen["body"]  # prose 는 json 모드 미사용


def test_openai_compat_structured_json_and_submodel(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return _ok_response('{"verdict": "pass"}')

    ad = OpenAICompatAdapter(DEEPSEEK_ENTRY, transport=_transport(handler))
    node = {
        "id": "verifier",
        "model": {"id": "deepseek-api", "submodel": "deepseek-v4-pro"},
        "output_contract": "structured_json",
        "output_schema": {"verdict": "str"},
    }
    res = asyncio.run(ad.call("검증하라", node, tmp_path))
    assert res.ok
    assert seen["body"]["model"] == "deepseek-v4-pro"  # 노드 submodel 이 registry 기본보다 우선
    assert seen["body"]["response_format"] == {"type": "json_object"}


def test_openai_compat_http_error(tmp_path):
    def handler(request):
        return httpx.Response(401, json={"error": {"message": "invalid key"}})

    ad = OpenAICompatAdapter(DEEPSEEK_ENTRY, transport=_transport(handler))
    res = asyncio.run(ad.call("q", {"id": "n"}, tmp_path))
    assert not res.ok and "401" in (res.error or "")


def test_openai_compat_empty_content_fails(tmp_path):
    ad = OpenAICompatAdapter(
        DEEPSEEK_ENTRY, transport=_transport(lambda r: _ok_response(content=""))
    )
    res = asyncio.run(ad.call("q", {"id": "n"}, tmp_path))
    assert not res.ok


def test_factory_dispatches_api_format():
    ad = build_adapter(DEEPSEEK_ENTRY)
    assert isinstance(ad, OpenAICompatAdapter)
    # anthropic 은 S13 에서 구현됐다 — 모르는 포맷은 여전히 NotImplementedError
    with pytest.raises(NotImplementedError):
        build_adapter({"id": "cohere-api", "interface": "api", "api": {"format": "cohere"}})


# ── 가용성 자동 감지 ─────────────────────────────────────────────────
@pytest.fixture(autouse=True)
def _clear_avail_cache():
    availability.clear_cache()
    yield
    availability.clear_cache()


def test_availability_cli(monkeypatch, tmp_path):
    entry = {"id": "claude-code", "interface": "cli", "command": "claude"}
    monkeypatch.setattr("backend.harness_catalog.shutil.which", lambda c: None)
    ok, reason = availability.check_availability(entry)
    assert not ok and "not installed" in reason

    availability.clear_cache()
    monkeypatch.setattr("backend.harness_catalog.shutil.which", lambda c: "/usr/bin/claude")
    auth = tmp_path / "cred.json"
    entry["auth_file"] = str(auth)
    ok, reason = availability.check_availability(entry)
    assert not ok and "Auth required" in reason

    availability.clear_cache()
    auth.write_text("{}")
    ok, _ = availability.check_availability(entry)
    assert ok


def test_availability_unsupported_cli_adapter():
    ok, reason = availability.check_availability(
        {"id": "qwen-cli", "interface": "cli", "command": "qwen"}
    )
    assert not ok and "adapter not implemented" in reason


def test_availability_api_key(monkeypatch):
    entry = dict(DEEPSEEK_ENTRY)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    ok, reason = availability.check_availability(entry)
    assert not ok and "DEEPSEEK_API_KEY" in reason

    availability.clear_cache()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    ok, _ = availability.check_availability(entry)
    assert ok


def test_availability_manual_override():
    ok, reason = availability.check_availability(
        {"id": "qwen-cli", "interface": "cli", "command": "qwen",
         "available": False, "unavailable_reason": "정책 사망"}
    )
    assert not ok and reason == "정책 사망"


def test_availability_local_probe(monkeypatch):
    entry = {
        "id": "qwen-local", "interface": "api",
        "api": {"format": "openai_compat", "base_url": "http://localhost:11434/v1", "api_key_env": None},
    }
    monkeypatch.setattr("backend.availability._probe_port", lambda u: False)
    ok, reason = availability.check_availability(entry)
    assert not ok and "Ollama" in reason

    availability.clear_cache()
    monkeypatch.setattr("backend.availability._probe_port", lambda u: True)
    ok, _ = availability.check_availability(entry)
    assert ok


def test_availability_unknown_api_format_not_implemented(monkeypatch):
    # anthropic 은 S13 에서 구현됐다 — 모르는 포맷(cohere)이 "어댑터 미구현" 을 낸다
    monkeypatch.setenv("COHERE_API_KEY", "sk-test")
    ok, reason = availability.check_availability(
        {"id": "cohere-api", "interface": "api",
         "api": {"format": "cohere", "api_key_env": "COHERE_API_KEY"}}
    )
    assert not ok and "adapter not implemented" in reason


# ── 비용 추적 + routing/query_features/outcome 영속화 ────────────────
def _mini_structure(model_id="priced"):
    return {
        "meta": {"id": "mini", "name": "mini", "status": "draft"},
        "graph": {
            "nodes": [{"id": "solver", "model": {"id": model_id}, "role_prompt": "풀어라"}],
            "edges": [],
            "final_output": "solver",
        },
        "policy": {},
    }


def test_cost_and_routing_persisted(tmp_path):
    models = [{"id": "priced", "interface": "api",
               "pricing": {"input_per_mtok": 1.0, "output_per_mtok": 2.0}}]
    runner = TeamRunner(
        _mini_structure(), "질문",
        registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=lambda e: MockAdapter(e), models=models,
    )
    run = asyncio.run(runner.run())
    assert run["status"] == "completed"
    assert run["outcome"]["loop_iterations"] == 0
    assert run["outcome"]["stopped_by_user"] is False
    rec = run["node_executions"][0]
    assert rec["interface"] == "api"
    # MockAdapter tokens: input=len(prompt)//4, output=len(text)//4 → 단가 반영
    tk = rec["tokens"]
    expected = round(tk["input"] / 1e6 * 1.0 + tk["output"] / 1e6 * 2.0, 6)
    assert rec["cost_usd"] == expected
    assert run["totals"]["cost_usd"] == expected


def test_cost_none_for_subscription_models(tmp_path):
    models = [{"id": "priced", "pricing": None}]
    runner = TeamRunner(
        _mini_structure(), "질문",
        registry_dir=REGISTRY, runs_root=tmp_path,
        adapter_factory=lambda e: MockAdapter(e), models=models,
    )
    run = asyncio.run(runner.run())
    assert run["node_executions"][0]["cost_usd"] is None
    assert run["totals"]["cost_usd"] == 0.0
