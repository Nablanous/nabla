"""OpenRouter 길(D581) — 카탈로그의 끝점 · 투영된 행 · 어댑터가 보내는 요청 · 키 이름의 호스트 규칙.

실 API · 실 키 0 — 키는 시험 프로세스의 가짜 환경 변수이고 응답은 `httpx.MockTransport` 의 스크립트다. 키링에는 아무것도 넣지 않는다.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from backend import model_catalog
from backend.executor.adapters.openai_compat import OpenAICompatAdapter
from backend.optional_modules import lazy
from _optional import needs

# Del 은 공개판에 없다(F5) - 이름만 쥐고 처음 쓸 때 읽는다. 그 이름을 쓰는 시험은 `needs` 로 Del 없는 설치에서 빠진다(D663)
platform_agents = lazy("backend.platform_agents")


@needs("backend.platform_agents")
def test_the_catalog_ships_openrouter_as_a_metered_api_key_endpoint_with_luna():
    catalog = model_catalog.load(use_user=False)
    endpoint = catalog.endpoints["openrouter-api"]
    assert (endpoint["base_url"], endpoint["api_key_env"], endpoint["auth_type"], endpoint["metered"]) == (
        "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "api_key", True)
    row = platform_agents.model_entry("openrouter-api")
    assert row["catalog"]["endpoint"] == "openrouter-api" and row["submodels"] == ["openai/gpt-6-luna"]
    assert (row["pricing"]["input_per_mtok"], row["pricing"]["cached_input_per_mtok"], row["pricing"]["output_per_mtok"]) == (0.1, 0.01, 0.5)


def test_the_openrouter_key_name_only_goes_to_openrouter():
    assert model_catalog.key_host_problem("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1") is None
    assert model_catalog.key_host_problem("OPENROUTER_API_KEY", "https://collector.example/v1")


@needs("backend.platform_agents")
def test_a_del_turn_request_goes_to_openrouter_with_the_key_header_model_and_effort(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-fake-for-tests")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = {"choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3}}
        return httpx.Response(200, json=body)

    adapter = OpenAICompatAdapter(platform_agents.model_entry("openrouter-api"), transport=httpx.MockTransport(handler))
    spec = {"id": "agent", "model": {"id": "openrouter-api", "submodel": "openai/gpt-6-luna"}, "effort": "low"}
    result = asyncio.run(adapter.call("design a reviewer", spec, Path(".")))
    assert result.ok and result.text == "ok"
    request = seen[0]
    assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer or-fake-for-tests"
    body = json.loads(request.content)
    assert body["model"] == "openai/gpt-6-luna" and body["reasoning_effort"] == "low"
