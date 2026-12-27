"""임베딩 제공자(D175 — 의미 검색은 opt-in) — DB 없이. 기본은 `none` 이고, `ollama` · `openai`(OpenAI 호환 — OpenRouter 포함)는 env 로 고른다.
끝점의 어떤 이상한 답도 같은 오류 하나가 되고(교차 검토 P2-2), 키와 원문은 오류 · 상태 · repr 에 실리지 않는다."""
from __future__ import annotations

import json
import math

import httpx
import pytest

from backend import env as nabla_env
from backend.memory import embeddings
from backend.memory import keys as memory_keys
from backend.memory.embeddings import (EmbeddingError, OllamaEmbedder, OpenAIEmbedder, configured, selection,
                                       valid_vector)

KEY = "sk-test-" + "x" * 24
ENV_NAMES = (embeddings.ENV_PROVIDER, embeddings.ENV_MODEL, embeddings.ENV_BASE_URL, embeddings.ENV_KEY_ENV,
             "OPENAI_API_KEY", "OPENROUTER_API_KEY")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    # Nabla 가 올린 이름의 기록은 프로세스 전역이다 - 앞 시험의 저장이 남긴 기록이 셸 키를 설정의 사본으로 보이게 하지 않게 시험마다 새로 둔다
    settings_name = nabla_env._norm(embeddings.SETTINGS_KEY_ENV)
    monkeypatch.setattr(nabla_env, "_NABLA_NAMES", {n for n in nabla_env._NABLA_NAMES if n != settings_name})


def _openai(handler):
    return OpenAIEmbedder("http://127.0.0.1:11434/v1", "m", KEY, transport=httpx.MockTransport(handler))


def _answer(payload, status=200):
    raw = payload if isinstance(payload, (bytes, str)) else json.dumps(payload, allow_nan=True)
    return lambda request: httpx.Response(status, content=raw.encode() if isinstance(raw, str) else raw,
                                          headers={"content-type": "application/json"})


# ── 제공자 선택 ──────────────────────────────────────────────────────
def test_the_default_is_keyword_only_with_no_provider(monkeypatch):
    sel = selection()
    assert sel.provider == "none" and sel.embedder is None and not sel.opted_in and configured() is None
    assert embeddings.ENV_PROVIDER in sel.reason and "off" in sel.reason
    monkeypatch.setenv(embeddings.ENV_PROVIDER, "NONE")                       # 대소문자를 가리지 않는다
    assert selection().provider == "none" and not selection().opted_in


def test_an_unknown_provider_is_off_with_a_reason_but_counts_as_opted_in(monkeypatch):
    monkeypatch.setenv(embeddings.ENV_PROVIDER, "cohere")
    sel = selection()
    assert sel.embedder is None and sel.opted_in and "not a known embedding provider" in sel.reason


def test_ollama_uses_its_local_defaults(monkeypatch):
    monkeypatch.setenv(embeddings.ENV_PROVIDER, "ollama")
    sel = selection()
    assert isinstance(sel.embedder, OllamaEmbedder)
    assert (sel.model, sel.base_url) == ("nomic-embed-text", "http://127.0.0.1:11434") and sel.api_key_env is None
    monkeypatch.setenv(embeddings.ENV_MODEL, "mxbai-embed-large")
    monkeypatch.setenv(embeddings.ENV_BASE_URL, "http://localhost:11500")
    assert (selection().model, selection().base_url) == ("mxbai-embed-large", "http://localhost:11500")


def test_openai_reads_its_key_from_the_named_variable_and_never_shows_it(monkeypatch):
    monkeypatch.setenv(embeddings.ENV_PROVIDER, "openai")
    sel = selection()
    assert sel.embedder is None and "OPENAI_API_KEY" in sel.reason                  # 키가 없으면 켜지지 않는다
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    sel = selection()
    assert isinstance(sel.embedder, OpenAIEmbedder) and sel.model == "text-embedding-3-small"
    assert sel.base_url == "https://api.openai.com/v1" and sel.api_key_env == "OPENAI_API_KEY"
    shown = json.dumps(sel.describe()) + repr(sel.embedder) + repr(sel)
    assert KEY not in shown


def test_openrouter_is_the_openai_compatible_provider_with_its_own_url_model_and_key_variable(monkeypatch):
    monkeypatch.setenv(embeddings.ENV_PROVIDER, "openai")
    monkeypatch.setenv(embeddings.ENV_BASE_URL, "https://openrouter.ai/api/v1")
    monkeypatch.setenv(embeddings.ENV_MODEL, "openai/text-embedding-3-small")
    monkeypatch.setenv(embeddings.ENV_KEY_ENV, "OPENROUTER_API_KEY")
    monkeypatch.setenv("OPENAI_API_KEY", "not-this-one")
    assert "OPENROUTER_API_KEY" in selection().reason                               # 이름을 바꾸면 그 이름만 읽는다
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    seen = {}

    def handler(request):
        seen.update(url=str(request.url), auth=request.headers.get("authorization"), body=json.loads(request.content))
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.6, 0.8]}]})

    monkeypatch.setattr(embeddings, "TRANSPORT", httpx.MockTransport(handler))
    sel = selection()
    assert sel.describe() == {"provider": "openai", "model": "openai/text-embedding-3-small",
                              "base_url": "https://openrouter.ai/api/v1", "api_key_env": "OPENROUTER_API_KEY", "enabled": True}
    assert sel.embedder.embed(["hello"]) == [[0.6, 0.8]]
    assert seen == {"url": "https://openrouter.ai/api/v1/embeddings", "auth": "Bearer " + KEY,
                    "body": {"model": "openai/text-embedding-3-small", "input": ["hello"]}}


@pytest.mark.parametrize("name", ["NABLA_API_TOKEN", "NABLA_DATABASE_URL", "NABLA_MEMORY_KEY", "lower_case", "HAS SPACE", ""])
def test_the_key_variable_cannot_name_nablas_own_credentials(monkeypatch, name):
    monkeypatch.setenv(embeddings.ENV_PROVIDER, "openai")
    monkeypatch.setenv(embeddings.ENV_KEY_ENV, name)
    monkeypatch.setenv("NABLA_API_TOKEN", "local-api-token")
    sel = selection()
    if name == "":
        assert sel.api_key_env == "OPENAI_API_KEY"                                  # 비우면 기본 이름
        return
    assert sel.embedder is None and embeddings.ENV_KEY_ENV in sel.reason and "local-api-token" not in json.dumps(sel.describe())


def test_a_loopback_openai_compatible_server_needs_no_key_and_plain_http_elsewhere_is_refused(monkeypatch):
    monkeypatch.setenv(embeddings.ENV_PROVIDER, "openai")
    monkeypatch.setenv(embeddings.ENV_BASE_URL, "http://127.0.0.1:1234/v1")        # LM Studio · vLLM 같은 로컬 서버
    assert isinstance(selection().embedder, OpenAIEmbedder)
    monkeypatch.setenv(embeddings.ENV_BASE_URL, "http://10.1.2.3/v1")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    sel = selection()
    assert sel.embedder is None and "loopback" in sel.reason and KEY not in sel.reason


# ── OpenAI 호환 끝점 ─────────────────────────────────────────────────
def test_only_https_or_loopback_http_without_credentials():
    for url in ("http://10.0.0.5/v1", "ftp://127.0.0.1/v1", "https://user:pw@api.example.com/v1"):
        with pytest.raises(EmbeddingError):
            OpenAIEmbedder(url, "m")
    OpenAIEmbedder("https://api.example.com/v1", "m")
    OpenAIEmbedder("http://localhost:11434/v1", "m")


def test_a_good_answer_comes_back_in_input_order_and_sends_the_key_as_bearer():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"data": [{"index": 1, "embedding": [0.0, 1.0]},
                                                  {"index": 0, "embedding": [1, 0]}]})

    assert _openai(handler).embed(["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]
    assert seen["auth"] == "Bearer " + KEY


@pytest.mark.parametrize("handler", [
    _answer({"error": "boom"}, status=500),                                          # HTTP 실패
    _answer({"data": [{"embedding": [1.0, 0.0]}]}),                                  # 수가 다르다
    _answer({"data": [{"index": 0, "embedding": [1.0]}, {"index": 0, "embedding": [1.0]}]}),   # 순번이 겹친다
    _answer({"data": [{"embedding": []}, {"embedding": []}]}),                       # 빈 벡터
    _answer({"data": [{"embedding": [math.nan, 1.0]}, {"embedding": [1.0, 1.0]}]}),  # NaN
    _answer({"data": [{"embedding": [1.0, "x"]}, {"embedding": [1.0, 1.0]}]}),       # 숫자가 아니다
    _answer({"data": [{"embedding": [True, 1.0]}, {"embedding": [1.0, 1.0]}]}),      # bool 은 숫자가 아니다
    _answer({"data": [{"embedding": [1e100, 1.0]}, {"embedding": [1.0, 1.0]}]}),     # 유한하지만 float32 밖
    _answer({"data": [{"embedding": [1.0, 0.0]}, {"embedding": [1.0]}]}),            # 차원이 섞였다
    _answer({"data": "not a list"}),
    _answer(["not", "an", "object"]),
    _answer(b"not json at all"),
])
def test_any_broken_answer_is_one_embedding_error_without_the_key(handler):
    with pytest.raises(EmbeddingError) as err:
        _openai(handler).embed(["a", "b"])
    assert KEY not in str(err.value) and "boom" not in str(err.value)


def test_an_unreachable_endpoint_is_an_embedding_error():
    def down(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(EmbeddingError, match="not reachable"):
        _openai(down).embed(["a"])


# ── Ollama ──────────────────────────────────────────────────────────
def test_ollama_posts_to_its_embed_api_and_reads_embeddings_in_order():
    seen = {}

    def handler(request):
        seen.update(url=str(request.url), auth=request.headers.get("authorization"), body=json.loads(request.content))
        return httpx.Response(200, json={"model": "nomic-embed-text", "embeddings": [[1, 0], [0.0, 1.0]]})

    emb = OllamaEmbedder("http://127.0.0.1:11434", "nomic-embed-text", transport=httpx.MockTransport(handler))
    assert emb.embed(["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]
    assert seen == {"url": "http://127.0.0.1:11434/api/embed", "auth": None,
                    "body": {"model": "nomic-embed-text", "input": ["a", "b"]}}


@pytest.mark.parametrize("handler", [
    _answer({"error": "model not found"}, status=404),
    _answer({"embeddings": [[1.0, 0.0]]}),                                            # 수가 다르다
    _answer({"embeddings": "nope"}),
    _answer({"embeddings": [[math.inf, 0.0], [1.0, 0.0]]}),
    _answer({"no": "embeddings"}),
])
def test_a_broken_ollama_answer_is_one_embedding_error(handler):
    emb = OllamaEmbedder("http://127.0.0.1:11434", "m", transport=httpx.MockTransport(handler))
    with pytest.raises(EmbeddingError):
        emb.embed(["a", "b"])


def test_valid_vectors_are_finite_numbers_within_the_dimension_cap():
    assert valid_vector([0.1, 2, -3.5])
    for bad in ([], None, [math.inf], [math.nan], ["1"], [True], [0.0] * 16001, (1.0, 2.0), [1e100], [-3.5e38]):
        assert not valid_vector(bad)
    assert valid_vector([3.4e38, -3.4e38, 1e-45])


@pytest.mark.parametrize("provider", ["ollama", "openai"])
@pytest.mark.parametrize("base", ["http://[::1:11434", "http://localhost:port", "https://[gateway/v1"])
def test_a_malformed_base_url_turns_semantic_search_off_without_raising(monkeypatch, provider, base):
    """꼴이 틀린 바탕 주소(닫히지 않은 IPv6 괄호 · 숫자가 아닌 포트)는 꺼짐과 까닭이다 — `ValueError` 가 lifespan 의 `opted_in` 까지 번져
    서버 기동을 막지 않는다(교차 검토 12차 P2-2). 키가 있어도 없어도 까닭은 주소다."""
    monkeypatch.setenv(embeddings.ENV_PROVIDER, provider)
    monkeypatch.setenv(embeddings.ENV_BASE_URL, base)
    sel = embeddings.selection()
    assert sel.embedder is None and sel.reason == "NABLA_MEMORY_EMBEDDINGS_BASE_URL is not a valid URL"
    assert embeddings.opted_in() is True and embeddings.configured() is None
    assert sel.describe()["base_url"] is None and embeddings.loopback(base) is False


@pytest.mark.parametrize("provider", ["ollama", "openai"])
@pytest.mark.parametrize("base", ["https://gateway.example/v1?route=a", "https://gateway.example/v1#part", "https://gateway.example/v1?",
                                  "http://127.0.0.1:11434/#"])
def test_a_base_url_with_a_query_or_fragment_is_refused(monkeypatch, provider, base):
    """요청 경로를 바탕 주소 뒤에 붙이므로 질의 · 조각이 든 주소는 그 경로를 질의 · 조각 안에 넣어 다른 주소를 불렀다(교차 검토 Codex P3-1 —
    `…/v1?route=a` 가 `…/v1?route=a/embeddings`). 꺼짐과 까닭이고 요청은 나가지 않는다. 상태에는 질의 · 조각을 뺀 주소가 보인다."""
    calls: list = []
    monkeypatch.setattr(embeddings, "TRANSPORT", httpx.MockTransport(lambda req: calls.append(req) or httpx.Response(500)))
    monkeypatch.setenv(embeddings.ENV_PROVIDER, provider)
    monkeypatch.setenv(embeddings.ENV_BASE_URL, base)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    sel = embeddings.selection()
    assert sel.embedder is None and sel.reason == "NABLA_MEMORY_EMBEDDINGS_BASE_URL must not have a query string or fragment"
    assert sel.describe()["base_url"] == base.split("?")[0].split("#")[0] and calls == []
    with pytest.raises(embeddings.EmbeddingError, match="query string or fragment"):
        embeddings.PROVIDERS[provider].factory(base, "some-model", "sk-test-not-real")


def test_a_malformed_base_url_does_not_stop_the_server(monkeypatch, tmp_path):
    """같은 설정으로 서버가 뜬다 — lifespan 이 제공자를 고른 설치에서 벡터 채우기를 띄우기 전에 `opted_in` 을 부른다."""
    from fastapi.testclient import TestClient

    from backend.main import create_app

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_ALLOWED_HOSTS", "testserver")
    monkeypatch.setenv(embeddings.ENV_PROVIDER, "ollama")
    monkeypatch.setenv(embeddings.ENV_BASE_URL, "http://[::1:11434")
    with TestClient(create_app()) as client:
        assert client.get("/health").status_code == 200


def test_nablas_own_credentials_are_never_the_key_variable():
    """금지 목록은 `env.ALWAYS_PRIVATE`(Nabla 가 자식에게 넘기지 않는 자격 전부)와 기억 열쇠다 — 따로 적은 표가 터미널 훅 키를 빠뜨렸다
    (교차 검토 12차 P3-1)."""
    assert embeddings.NOT_KEY_ENVS == nabla_env.ALWAYS_PRIVATE | {memory_keys.ENV}
    assert "NABLA_TERMINAL_HOOK_KEY" in embeddings.NOT_KEY_ENVS


@pytest.mark.parametrize("name", sorted(nabla_env.ALWAYS_PRIVATE | {memory_keys.ENV}))
def test_each_nabla_credential_is_refused_as_the_key_variable(monkeypatch, name):
    """그 이름을 키 변수로 고르면 제공자를 만들지 않는다 — 값이 끝점의 Authorization 헤더로 나가지 않게."""
    calls: list = []
    monkeypatch.setattr(embeddings, "TRANSPORT", httpx.MockTransport(lambda req: calls.append(req) or httpx.Response(500)))
    monkeypatch.setenv(embeddings.ENV_PROVIDER, "openai")
    monkeypatch.setenv(embeddings.ENV_KEY_ENV, name)
    monkeypatch.setenv(name, "fake-credential-value")
    sel = embeddings.selection()
    assert sel.embedder is None and "Nabla's own credentials" in sel.reason and calls == []
    assert "fake-credential-value" not in json.dumps(sel.describe())


def test_the_status_never_shows_credentials_in_the_base_url(monkeypatch):
    """주소에 자격을 넣은 설정은 거절되고(`user:pass@`), 상태에 보이는 주소에는 사용자 정보 · 질의가 없다."""
    monkeypatch.setenv(embeddings.ENV_PROVIDER, "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    monkeypatch.setenv(embeddings.ENV_BASE_URL, "https://someone:hunter2@gateway.example/v1?key=abc123")
    sel = embeddings.selection()
    shown = json.dumps(sel.describe())
    assert sel.embedder is None and sel.describe()["base_url"] == "https://gateway.example/v1"
    assert "hunter2" not in shown and "abc123" not in shown and "sk-test-not-real" not in shown
    assert embeddings.shown_url("http://[::1]:11434/") == "http://[::1]:11434/"


def test_settings_persist_provider_and_store_api_key_in_dotenv_without_ever_displaying_it(monkeypatch, tmp_path):
    """Settings 의 임베딩 설정은 `config/memory-embeddings.json` 에, OpenAI 호환 키는 `.env` 에만 저장하고 응답에는 키(와 꼬리 글자)를 절대 싣지 않는다."""
    from fastapi.testclient import TestClient

    from backend.main import create_app

    secret = "sk-embed-secret-9876543210abcdef"
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_ALLOWED_HOSTS", "testserver")
    with TestClient(create_app()) as client:
        init = client.get("/api/settings/memory-embeddings").json()
        assert init["provider"] == "none" and init["api_key_configured"] is False and init["status"]["enabled"] is False

        ollama = client.put("/api/settings/memory-embeddings", json={
            "provider": "ollama",
            "base_url": "http://127.0.0.1:11434",
            "model": "nomic-embed-text",
        })
        assert ollama.status_code == 200
        doc = ollama.json()
        assert doc["provider"] == "ollama" and doc["status"]["enabled"] is True
        assert isinstance(embeddings.selection().embedder, OllamaEmbedder)

        openai = client.put("/api/settings/memory-embeddings", json={
            "provider": "openai-compatible",
            "base_url": "https://api.openai.com/v1",
            "model": "text-embedding-3-small",
            "api_key": secret,
        })
        assert openai.status_code == 200
        body_text = openai.text + client.get("/api/settings/memory-embeddings").text
        assert secret not in body_text and "abcdef" not in body_text and "masked" not in openai.json()
        saved_cfg = (tmp_path / "config" / "memory-embeddings.json").read_text(encoding="utf-8")
        assert secret not in saved_cfg and "api_key" not in saved_cfg
        dotenv_text = (tmp_path / ".env").read_text(encoding="utf-8")
        assert f"{embeddings.SETTINGS_KEY_ENV}={secret}" in dotenv_text
        assert openai.json()["api_key_configured"] is True and openai.json()["api_key_source"] == "file"
        assert openai.json()["status"]["enabled"] is True

        # 모델만 바꾸면 이미 저장된 키는 그대로 유지된다
        updated = client.put("/api/settings/memory-embeddings", json={
            "provider": "openai",
            "base_url": "https://api.openai.com/v1",
            "model": "text-embedding-3-large",
        }).json()
        assert updated["model"] == "text-embedding-3-large" and updated["api_key_configured"] is True
        assert updated["status"]["enabled"] is True

        # 키 비우기
        cleared = client.put("/api/settings/memory-embeddings", json={
            "provider": "openai",
            "base_url": "https://api.openai.com/v1",
            "model": "text-embedding-3-large",
            "clear_api_key": True,
        }).json()
        assert cleared["api_key_configured"] is False and cleared["status"]["enabled"] is False
        assert secret not in (tmp_path / ".env").read_text(encoding="utf-8")

        # None 으로 되돌리면 의미 검색이 꺼진다
        off = client.put("/api/settings/memory-embeddings", json={"provider": "none"}).json()
        assert off["provider"] == "none" and off["status"]["enabled"] is False
        assert not embeddings.opted_in()


def test_a_saved_cloud_key_never_reaches_a_local_server_until_a_key_is_saved_for_it(monkeypatch, tmp_path):
    """클라우드 키를 저장한 채 Local models 의 Use for Memory 처럼 제공자를 루프백 서버로 옮겨도 그 키는 로컬 서버의 Authorization 으로 나가지 않는다.
    그 로컬 주소에 키를 넣으면 그 주소로만 나가고, 그 키는 다른 주소로 따라가지 않는다."""
    from fastapi.testclient import TestClient

    from backend.main import create_app

    cloud_key, local_key = "sk-cloud-" + "c" * 24, "lm-local-" + "l" * 24
    seen: list[tuple[str, str | None]] = []

    def endpoint(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.headers.get("authorization")))
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1, 0.2]}]})

    monkeypatch.setattr(embeddings, "TRANSPORT", httpx.MockTransport(endpoint))
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_ALLOWED_HOSTS", "testserver")
    local = "http://127.0.0.1:1234/v1"
    with TestClient(create_app()) as client:
        put = lambda **body: client.put("/api/settings/memory-embeddings", json={"provider": "openai", "model": "embed", **body})
        assert put(base_url="https://api.openai.com/v1", api_key=cloud_key).status_code == 200
        assert put(base_url=local).status_code == 200                      # Use for Memory 는 키를 보내지 않는다
        embeddings.selection().embedder.embed(["x"])
        assert seen.pop() == ("127.0.0.1", None)

        assert put(base_url=local, api_key=local_key).status_code == 200
        embeddings.selection().embedder.embed(["x"])
        assert seen.pop() == ("127.0.0.1", f"Bearer {local_key}")
        assert cloud_key not in (tmp_path / "config" / "memory-embeddings.json").read_text(encoding="utf-8")

        # 그 키는 다른 로컬 서버로 따라가지 않는다
        assert put(base_url="http://127.0.0.1:8080/v1").status_code == 200
        embeddings.selection().embedder.embed(["x"])
        assert seen.pop() == ("127.0.0.1", None)


def test_a_key_saved_before_keys_named_their_endpoint_goes_only_to_remote_endpoints(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    (tmp_path / ".env").write_text(f"{embeddings.SETTINGS_KEY_ENV}={KEY}\n", encoding="utf-8")   # 설정 화면이 넣은 키다
    monkeypatch.setenv(embeddings.SETTINGS_KEY_ENV, KEY)
    monkeypatch.setattr(embeddings, "CLOSE_PAID_PROVIDERS", False)
    config = tmp_path / "config" / "memory-embeddings.json"
    config.parent.mkdir(parents=True)
    for base, key in (("https://api.openai.com/v1", KEY), ("http://127.0.0.1:1234/v1", None)):
        config.write_text(json.dumps({"provider": "openai", "base_url": base, "model": "m"}), encoding="utf-8")
        assert selection().embedder._key == key, base


@pytest.mark.parametrize("key_env", ["EMB_SHELL_KEY", embeddings.SETTINGS_KEY_ENV])
def test_the_saved_key_address_binds_only_the_key_settings_saved(monkeypatch, tmp_path, key_env):
    """셸이 댄 키(`ENV_KEY_ENV` 가 가리킨 다른 이름이든, 설정 이름을 셸에서 export 했든)는 설정 파일의 키 주소 기록과 무관한 자격이다."""
    shell_key = "shell-" + "s" * 24
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv(key_env, shell_key)
    if key_env != embeddings.SETTINGS_KEY_ENV:
        monkeypatch.setenv(embeddings.ENV_KEY_ENV, key_env)
    config = tmp_path / "config" / "memory-embeddings.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"provider": "openai", "base_url": "http://127.0.0.1:1234/v1", "model": "m",
                                  embeddings.KEY_SAVED_FOR: "https://api.openai.com/v1"}), encoding="utf-8")
    assert selection().embedder._key == shell_key


def _saved_remote_key(monkeypatch, tmp_path, key):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(embeddings, "CLOSE_PAID_PROVIDERS", False)
    monkeypatch.setenv(embeddings.SETTINGS_KEY_ENV, "")     # 저장이 이 프로세스에 올리는 키를 시험이 끝나면 걷는다
    monkeypatch.delenv(embeddings.SETTINGS_KEY_ENV)
    embeddings.save_settings({"provider": "openai", "base_url": "https://emb-a.example/v1", "model": "m", "api_key": key})
    sel = selection()
    assert (sel.base_url, sel.embedder._key) == ("https://emb-a.example/v1", key)


def test_a_key_change_never_pairs_the_new_key_with_the_old_address(monkeypatch, tmp_path):
    """저장은 키를 쓰고 주소를 쓴다 - 그 사이에 읽은 쪽(다른 프로세스 · 멈춘 저장)은 새 키를 옛 주소로 보내지 않는다."""
    old_key, new_key = "sk-old-" + "o" * 24, "lm-new-" + "n" * 24
    _saved_remote_key(monkeypatch, tmp_path, old_key)
    real_put, between = embeddings._put_key, []

    def put_then_read(value):
        real_put(value)
        between.append(selection())                 # 키는 새것, 주소는 아직 쓰기 전이다

    monkeypatch.setattr(embeddings, "_put_key", put_then_read)
    embeddings.save_settings({"provider": "openai", "base_url": "http://127.0.0.1:1234/v1", "model": "m", "api_key": new_key})
    # 디스크의 새 키는 옛 주소에 묶인 지문과 맞지 않아 빠지고, 키가 필요한 그 원격 주소는 꺼진 채로 읽힌다
    assert len(between) == 1 and between[0].base_url == "https://emb-a.example/v1" and between[0].embedder is None
    sel = selection()
    assert (sel.base_url, sel.embedder._key) == ("http://127.0.0.1:1234/v1", new_key)


def test_a_refused_key_leaves_the_saved_settings_as_they_were(monkeypatch, tmp_path):
    _saved_remote_key(monkeypatch, tmp_path, KEY)
    config = tmp_path / "config" / "memory-embeddings.json"
    before = config.read_text(encoding="utf-8")

    def refuse(value):
        raise embeddings.credentials.CredentialError("refused")

    monkeypatch.setattr(embeddings, "_put_key", refuse)
    with pytest.raises(ValueError, match="refused"):
        embeddings.save_settings({"provider": "openai", "base_url": "http://127.0.0.1:1234/v1", "model": "m", "api_key": "other"})
    assert config.read_text(encoding="utf-8") == before
    assert selection().embedder._key == KEY


def test_a_reader_in_this_process_waits_for_a_key_change_to_finish(monkeypatch, tmp_path):
    """같은 프로세스의 다른 스레드(기동 backfill 등)는 키와 주소가 다 바뀐 뒤에 읽는다."""
    import threading

    old_key, new_key = "sk-old-" + "o" * 24, "lm-new-" + "n" * 24
    _saved_remote_key(monkeypatch, tmp_path, old_key)
    real_put, in_put, release = embeddings._put_key, threading.Event(), threading.Event()

    def slow_put(value):
        real_put(value)
        in_put.set()
        release.wait(10)

    monkeypatch.setattr(embeddings, "_put_key", slow_put)
    saver = threading.Thread(target=embeddings.save_settings, args=(
        {"provider": "openai", "base_url": "http://127.0.0.1:1234/v1", "model": "m", "api_key": new_key},))
    saver.start()
    assert in_put.wait(10)
    seen = []
    reader = threading.Thread(target=lambda: seen.append(selection()))
    reader.start()
    reader.join(0.3)
    blocked = reader.is_alive()
    release.set()
    saver.join(10)
    reader.join(10)
    assert blocked and len(seen) == 1
    assert (seen[0].base_url, seen[0].embedder._key) == ("http://127.0.0.1:1234/v1", new_key)


def test_a_key_another_process_deleted_is_not_sent_from_this_processs_stale_copy(monkeypatch, tmp_path):
    """다른 프로세스가 설정의 키를 지우면 이 프로세스 환경에는 기동 때 `.env` 에서 올린 사본이 남는다 - 그 사본은 셸의 키가 아니라 지워진 키다."""
    old_key = "sk-old-" + "o" * 24
    _saved_remote_key(monkeypatch, tmp_path, old_key)
    dotenv = tmp_path / ".env"
    # 다른 프로세스의 지우기: 디스크의 줄과 묶음만 사라지고, 이 프로세스에는 Nabla 가 올린 사본이 그대로다
    embeddings.credentials.edit_dotenv(dotenv, {embeddings.SETTINGS_KEY_ENV: ""})
    config = tmp_path / "config" / "memory-embeddings.json"
    config.write_text(json.dumps({"provider": "openai", "base_url": "https://emb-a.example/v1", "model": "m"}), encoding="utf-8")
    assert nabla_env.is_nabla_env(embeddings.SETTINGS_KEY_ENV) and embeddings._env(embeddings.SETTINGS_KEY_ENV) == old_key
    sel = selection()
    assert sel.embedder is None and "needs an API key" in sel.reason
    # Settings 도 같은 판정이다 - 지워진 키를 "셸에 있다" 로 보이지 않는다
    assert embeddings._key_status() == {"configured": False, "source": None}
    assert embeddings.load_settings()["api_key_configured"] is False

    # 같은 값이라도 Nabla 가 올리지 않은 셸의 값이면 사람이 따로 댄 키다
    monkeypatch.setattr(nabla_env, "_NABLA_NAMES", set())
    assert selection().embedder._key == old_key
    assert embeddings._key_status() == {"configured": True, "source": "env"}


def test_a_key_another_process_replaced_is_read_from_its_store_not_this_processs_copy(monkeypatch, tmp_path):
    """다른 프로세스가 키와 주소를 바꾸면 이 프로세스 환경에는 옛 키가 남는다 - 설정 화면의 키는 디스크의 정본에서 읽고, 그 주소의 지문과 맞을 때만 간다."""
    old_key, new_key = "sk-old-" + "o" * 24, "lm-new-" + "n" * 24
    _saved_remote_key(monkeypatch, tmp_path, old_key)
    config = tmp_path / "config" / "memory-embeddings.json"
    old_binding = config.read_text(encoding="utf-8")
    # 다른 프로세스의 저장: 디스크의 키 · 주소 · 지문만 바뀌고 이 프로세스의 사본은 옛 키 그대로다
    embeddings.save_settings({"provider": "openai", "base_url": "http://127.0.0.1:1234/v1", "model": "m", "api_key": new_key})
    monkeypatch.setenv(embeddings.SETTINGS_KEY_ENV, old_key)
    sel = selection()
    assert (sel.base_url, sel.embedder._key) == ("http://127.0.0.1:1234/v1", new_key)

    # 그 저장이 키만 쓰고 멈췄다: 디스크의 새 키는 옛 주소의 지문과 맞지 않고, 사본의 옛 키는 보내지 않는다
    config.write_text(old_binding, encoding="utf-8")
    sel = selection()
    assert sel.base_url == "https://emb-a.example/v1" and sel.embedder is None
    assert "needs an API key" in sel.reason
    assert old_key not in config.read_text(encoding="utf-8") and new_key not in config.read_text(encoding="utf-8")


def test_settings_reject_invalid_urls_or_providers_without_echoing_secrets(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from backend.main import create_app

    secret = "sk-never-echo-this-fixture-5555"
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setenv("NABLA_ALLOWED_HOSTS", "testserver")
    with TestClient(create_app()) as client:
        for payload in (
            {"provider": "cohere", "api_key": secret},
            {"provider": "openai", "base_url": "http://10.0.0.8/v1", "api_key": secret},
            {"provider": "openai", "base_url": f"https://user:{secret}@api.example.com/v1"},
            {"provider": "openai", "base_url": "https://api.example.com/v1?token=" + secret},
            {"provider": "openai", "api_key": [secret]},
        ):
            res = client.put("/api/settings/memory-embeddings", json=payload)
            assert res.status_code == 400
            assert secret not in res.text
