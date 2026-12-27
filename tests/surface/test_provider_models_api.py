"""프로바이더 모델 목록 프록시(S13) — 키는 프리셋 호스트로만 나가고 응답 어디에도 없다. 가짜 transport, 실 API 0."""
from __future__ import annotations

import json

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from backend import providers_api
from backend.main import create_app


@pytest.fixture(autouse=True)
def _no_dotenv(monkeypatch):
    """`list_models` 는 `load_env()` 를 먼저 부른다 — 이 기계 `.env` 의 키 유무가 결과를 가르면 안 된다(AGENTS.md 「테스트」)."""
    monkeypatch.setattr(providers_api, "load_env", lambda *a, **k: None)


# `local`·`custom` 은 이름을 직접 풀어 검사한다(S-20) — 실 DNS 를 타지 않게 표로 답한다(`.test` 는 어디서도 안 풀린다)
FAKE_DNS = {"some.host.test": ["203.0.113.7"], "localhost": ["127.0.0.1"], "evil.test": ["203.0.113.66"]}


@pytest.fixture(autouse=True)
def _fake_dns(monkeypatch):
    monkeypatch.setattr(providers_api, "_resolve", lambda host, port: list(FAKE_DNS[host]))

KEY = "sk-test-secret-value-9f8e7d"


def _transport(seen: dict, status: int = 200, body=None):
    def handler(req: httpx.Request):
        seen["url"] = str(req.url)
        seen["headers"] = dict(req.headers)
        if status != 200:
            return httpx.Response(status, text=body or "")
        return httpx.Response(200, json=body if body is not None else {"data": [{"id": "m-b"}, {"id": "m-a"}, {"id": "m-a"}]})
    return httpx.MockTransport(handler)


def test_lists_models_through_the_proxy_without_leaking_the_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    seen: dict = {}
    out = providers_api.list_models("openai", transport=_transport(seen))
    assert out == {"ok": True, "models": ["m-a", "m-b"], "error": None}
    assert seen["url"] == "https://api.openai.com/v1/models" and seen["headers"]["authorization"] == f"Bearer {KEY}"   # 프리셋 호스트로만
    assert KEY not in json.dumps(out)                                     # 응답 본문 어디에도 키가 없다


def test_anthropic_uses_x_api_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    seen: dict = {}
    out = providers_api.list_models("anthropic", transport=_transport(seen))
    assert out["ok"] and seen["url"] == "https://api.anthropic.com/v1/models"
    assert seen["headers"]["x-api-key"] == KEY and seen["headers"]["anthropic-version"] and "authorization" not in seen["headers"]


def test_no_key_leaves_for_a_host_outside_the_preset(monkeypatch):
    """설계 회차 1 critical — 쿼리로 받은 호스트에는 어떤 키도 실리지 않는다: local·custom 은 키 없이, 고정 호스트 프리셋은 base_url 덮어쓰기 자체를 거절."""
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    seen: dict = {}
    out = providers_api.list_models("custom", base_url="http://some.host.test/v1", transport=_transport(seen))
    # custom — 키 없이 200. 연결은 검사한 주소로, 이름은 Host 헤더로 간다(S-20)
    assert out["ok"] and seen["url"] == "http://203.0.113.7/v1/models" and seen["headers"]["host"] == "some.host.test"
    assert "authorization" not in seen["headers"] and "x-api-key" not in seen["headers"]
    seen = {}
    out = providers_api.list_models("local", base_url="http://localhost:11434/v1", transport=_transport(seen))
    assert out["ok"] and "authorization" not in seen["headers"]                                 # local — 루프백, 키 없이 200
    with pytest.raises(ValueError, match="loopback"):
        providers_api.list_models("local", base_url="http://evil.test/v1", transport=_transport({}))    # local 은 루프백만(회차 2)
    for pid in ("openai", "anthropic", "deepseek", "xai"):
        with pytest.raises(ValueError, match="does not take a custom base_url"):
            providers_api.list_models(pid, base_url="http://evil.test/v1", transport=_transport({}))
    with pytest.raises(ValueError, match="http"):
        providers_api.list_models("custom", base_url="file:///etc/passwd", transport=_transport({}))


def test_upstream_error_bodies_are_not_echoed(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    out = providers_api.list_models("openai", transport=_transport({}, status=401, body=f"Incorrect API key provided: {KEY}"))
    assert out["ok"] is False and out["error"] == "api 401" and KEY not in json.dumps(out)


def test_a_missing_key_env_is_400_and_an_unknown_provider_404(monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="XAI_API_KEY"):
        providers_api.list_models("xai", transport=_transport({}))
    with pytest.raises(KeyError):
        providers_api.list_models("nope", transport=_transport({}))


async def test_the_routes_answer_presets_and_map_errors(monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/api/registry/providers")
        r404 = await c.get("/api/registry/providers/nope/models")
        r400 = await c.get("/api/registry/providers/xai/models")
        r400b = await c.get("/api/registry/providers/openai/models?base_url=http://evil.test/v1")
    assert r.status_code == 200 and {p["id"] for p in r.json()["providers"]} == set(providers_api.PROVIDERS)
    assert all("value" not in p for p in r.json()["providers"])
    assert r404.status_code == 404 and r400.status_code == 400 and r400b.status_code == 400


def test_openrouter_preset_uses_its_fixed_host_and_bearer_key(monkeypatch):
    """OpenRouter(D115) — 프리셋 호스트 고정, Bearer 키, 목록 상한은 OpenRouter 의 수백 종을 담을 만큼 넓다."""
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    seen: dict = {}
    out = providers_api.list_models("openrouter", transport=_transport(seen, body={"data": [{"id": f"vendor/model-{i}"} for i in range(300)]}))
    assert out["ok"] and len(out["models"]) == 300 and out["models"][0] == "vendor/model-0"
    assert seen["url"] == "https://openrouter.ai/api/v1/models" and seen["headers"]["authorization"] == f"Bearer {KEY}"
    with pytest.raises(ValueError):
        providers_api.list_models("openrouter", base_url="https://evil.example/v1")


def test_openrouter_verify_key_checks_key_endpoint_before_listing_models(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    calls: list[str] = []

    def bad_key_handler(req: httpx.Request):
        calls.append(str(req.url))
        if str(req.url).endswith("/key"):
            return httpx.Response(401, text=f"Invalid key {KEY}")
        return httpx.Response(200, json={"data": [{"id": "vendor/model-a"}]})

    out = providers_api.list_models("openrouter", verify_key=True, transport=httpx.MockTransport(bad_key_handler))
    assert out == {"ok": False, "models": [], "error": "api 401"}
    assert calls == ["https://openrouter.ai/api/v1/key"]
    assert KEY not in json.dumps(out)

    calls.clear()

    def good_key_handler(req: httpx.Request):
        calls.append(str(req.url))
        if str(req.url).endswith("/key"):
            return httpx.Response(200, json={"data": {"label": "ok"}})
        return httpx.Response(200, json={"data": [{"id": "vendor/model-b"}, {"id": "vendor/model-a"}]})

    ok_out = providers_api.list_models("openrouter", verify_key=True, transport=httpx.MockTransport(good_key_handler))
    assert ok_out == {"ok": True, "models": ["vendor/model-a", "vendor/model-b"], "error": None}
    assert calls == ["https://openrouter.ai/api/v1/key", "https://openrouter.ai/api/v1/models"]


def test_google_and_sakana_key_providers_use_fixed_hosts_and_clean_model_ids(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    monkeypatch.setenv("SAKANA_API_KEY", KEY)
    seen: dict = {}
    out = providers_api.list_models("google", transport=_transport(seen, body={"data": [{"id": "models/m-b"}, {"id": "models/m-a"}]}))
    assert out == {"ok": True, "models": ["m-a", "m-b"], "error": None}
    assert seen["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/models"
    assert seen["headers"]["authorization"] == f"Bearer {KEY}"

    bad = providers_api.list_models("google", transport=_transport({}, status=400, body=f"API_KEY_INVALID: {KEY}"))
    assert bad == {"ok": False, "models": [], "error": "api 401"}
    assert KEY not in json.dumps(bad)

    seen = {}
    sakana = providers_api.list_models("sakana", transport=_transport(seen, body={"data": [{"id": "m-sakana"}]}))
    assert sakana == {"ok": True, "models": ["m-sakana"], "error": None}
    assert seen["url"] == "https://api.sakana.ai/v1/models"
    assert seen["headers"]["authorization"] == f"Bearer {KEY}"

    for pid in ("google", "sakana"):
        with pytest.raises(ValueError, match="does not take a custom base_url"):
            providers_api.list_models(pid, base_url="https://evil.example/v1", transport=_transport({}))


def test_role_agent_filters_out_non_agent_cloud_models(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    rows = [
        {"id": "model-chat-a"},
        {"id": "dall-e-3"},
        {"id": "tts-1"},
        {"id": "model-mini-tts"},
        {"id": "model-native-audio"},
        {"id": "model-imagine-video"},
        {"id": "lyria-realtime"},
        {"id": "whisper-1"},
        {"id": "text-embedding-3-small"},
        {"id": "omni-moderation-latest"},
        {"id": "babbage-002"},
        {"id": "model-chat-b"},
    ]
    out = providers_api.list_models("openai", role="agent", transport=_transport({}, body={"data": rows}))
    assert out["ok"] is True
    assert out["models"] == ["model-chat-a", "model-chat-b"]
    assert {d["id"] for d in out["excluded_non_agent"]} == {
        "dall-e-3", "tts-1", "model-mini-tts", "model-native-audio", "model-imagine-video",
        "lyria-realtime", "whisper-1", "text-embedding-3-small", "omni-moderation-latest", "babbage-002",
    }


def test_role_agent_uses_modality_metadata_and_handles_native_models_and_malformed_payloads(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    openrouter_rows = [
        {"id": "vendor/multimodal-chat", "architecture": {"modality": "text+image->text", "input_modalities": ["text", "image"], "output_modalities": ["text"]}},
        {"id": "vendor/chat-image-helper", "architecture": {"modality": "text+image->text", "input_modalities": ["text", "image"], "output_modalities": ["text"]}},
        {"id": "vendor/arrow-image-reader", "architecture": {"modality": "text+image->text"}},
        {"id": "vendor/multimodal-omni", "architecture": {"modality": "text+image->text+image", "input_modalities": ["text", "image"], "output_modalities": ["text", "image"]}},
        {"id": "vendor/flash-image", "architecture": {"modality": "text+image->text+image", "input_modalities": ["text", "image"], "output_modalities": ["text", "image"]}},
        {"id": "vendor/no-meta-image-gen"},
        {"id": "vendor/image-studio", "architecture": {"modality": "text->image", "input_modalities": ["text"], "output_modalities": ["image"]}},
        {"id": "vendor/voice-synth", "architecture": {"modality": "text->audio", "output_modalities": ["audio"]}},
        {"id": "vendor/stt-only", "architecture": {"modality": "audio->text", "input_modalities": ["audio"], "output_modalities": ["text"]}},
        {"id": "vendor/embed-arrow", "architecture": {"modality": "text->embeddings"}},
        {"id": "vendor/typed-reranker", "type": "rerank"},
    ]
    or_out = providers_api.list_models("openrouter", role="agent", transport=_transport({}, body={"data": openrouter_rows}))
    assert or_out["ok"] is True
    assert or_out["models"] == [
        "vendor/arrow-image-reader",
        "vendor/chat-image-helper",
        "vendor/multimodal-chat",
        "vendor/multimodal-omni",
    ]
    assert {d["id"] for d in or_out["excluded_non_agent"]} == {
        "vendor/flash-image", "vendor/no-meta-image-gen", "vendor/image-studio", "vendor/voice-synth",
        "vendor/stt-only", "vendor/embed-arrow", "vendor/typed-reranker",
    }

    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    native_google = {
        "models": [
            {"name": "models/m-gen", "supportedGenerationMethods": ["generateContent", "countTokens"]},
            {"name": "models/m-flash-image", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/m-preview-tts", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/m-embed", "supportedGenerationMethods": ["embedContent"]},
            {"name": "models/m-predict-only", "supportedGenerationMethods": ["predict"]},
        ],
    }
    g_out = providers_api.list_models("google", role="agent", transport=_transport({}, body=native_google))
    assert g_out["ok"] is True
    assert g_out["models"] == ["m-gen"]
    assert {d["id"] for d in g_out["excluded_non_agent"]} == {"m-flash-image", "m-preview-tts", "m-embed", "m-predict-only"}

    # Malformed 200 payloads must report parse failure instead of crashing or returning empty model list.
    for bad_body in ({"error": {"message": "bad"}}, {"data": "not-a-list"}, 123, "plain"):
        bad_out = providers_api.list_models("openrouter", role="agent", transport=_transport({}, body=bad_body))
        assert bad_out == {"ok": False, "models": [], "error": "api response parse failed"}

    # Role filtering runs before MAX_MODELS truncation.
    monkeypatch.setattr(providers_api, "MAX_MODELS", 2)
    many_rows = [
        {"id": "a-non-agent-1", "architecture": {"output_modalities": ["image"]}},
        {"id": "a-non-agent-2", "architecture": {"output_modalities": ["audio"]}},
        {"id": "z-agent-1", "architecture": {"output_modalities": ["text"]}},
        {"id": "z-agent-2", "architecture": {"output_modalities": ["text"]}},
        {"id": "z-agent-3", "architecture": {"output_modalities": ["text"]}},
    ]
    capped = providers_api.list_models("openrouter", role="agent", transport=_transport({}, body={"data": many_rows}))
    assert capped["ok"] is True
    assert capped["models"] == ["z-agent-1", "z-agent-2"]
