"""로컬 모델 탐지 · 역할 분류 · 가용성 모델 설치 확인 · 로컬 새로 고침 · 추론 강도 전달 시험(실 네트워크 0)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend import availability, labs_descriptor, local_models, model_refresh, providers_api, single, storage
from backend.executor.adapters.openai_compat import OpenAICompatAdapter

_LABS_CASES = Path(__file__).resolve().parents[2] / "runtime" / "apps" / "server" / "src" / "nabla" / "labsEndpointCases.ndjson"
LABS_OK, LABS_STOPPED = "cad-qwen-4b@r999999999", "cad-qwen-4b@r7"


def _labs_doc(name: str) -> dict[str, Any]:
    """엔진과 함께 쓰는 판정 사례 표(`labsEndpointCases.ndjson`)의 descriptor 하나."""
    for line in _LABS_CASES.read_text(encoding="utf-8").split("\n"):
        if line and (case := json.loads(line)).get("name") == name:
            return case["doc"]
    raise KeyError(name)


def _mock_local_transport(routes: dict[tuple[str, str], tuple[int, Any]]) -> httpx.MockTransport:
    def handler(req: httpx.Request) -> httpx.Response:
        key = (req.method.upper(), str(req.url))
        if key in routes:
            status, payload = routes[key]
            if isinstance(payload, (dict, list)):
                return httpx.Response(status, json=payload)
            return httpx.Response(status, text=str(payload))
        if req.method.upper() == "POST" and str(req.url).endswith("/api/show"):
            body = json.loads(req.content.decode("utf-8"))
            show_key = ("POST", f"{req.url}#{body.get('name')}")
            if show_key in routes:
                status, payload = routes[show_key]
                return httpx.Response(status, json=payload)
        raise httpx.ConnectError(f"connection refused: {req.url}")

    return httpx.MockTransport(handler)


@pytest.mark.parametrize("api,model,here", [
    ({"base_url": "http://127.0.0.1:11434/v1", "model": "qwen3:8b"}, None, True),
    ({"base_url": "http://localhost:1234/v1"}, "qwen3-coder", True),
    ({"base_url": "http://127.0.0.1:11434/v1", "model": "gpt-oss:120b-cloud"}, None, False),
    ({"base_url": "http://127.0.0.1:11434/v1", "model": "qwen3:8b"}, "deepseek-v3.1:671b-cloud", False),
    ({"base_url": "http://127.0.0.1:4000/v1", "model": "gpt-5", "api_key_env": "PROXY_KEY"}, None, False),
    ({"base_url": "https://openrouter.ai/api/v1", "model": "qwen/qwen3-8b"}, None, False),
    ({"base_url": "http://192.168.0.9:11434/v1", "model": "qwen3:8b"}, None, False),
    ({}, None, False),
], ids=["ollama", "lm studio", "an ollama cloud model", "a cloud model the step picked", "a proxy with a key", "openrouter", "another computer", "no address"])
def test_text_stays_on_this_computer_only_with_a_model_that_runs_here(api, model, here):
    assert local_models.runs_here({"id": "m", "interface": "api", "api": api}, model) is here
    assert local_models.runs_here({"id": "m", "interface": "cli", "api": api}, model) is False


def test_a_labs_model_on_another_computer_connects_and_says_where_it_runs():
    docs = [_labs_doc("sound"), _labs_doc("sound: on a rented computer"), _labs_doc("sound: on another computer without a name")]
    rows = local_models.parse_labs_endpoints_payload(json.dumps(docs).encode("utf-8"), origin="http://127.0.0.1:47600")
    assert all(local_models.labs_row_connectable(row) and local_models.is_loopback_url(row["base_url"]) for row in rows)
    assert [(row["cost_class"], row["locality"], row["runs_on"]) for row in rows] == [
        ("local", "local", None), ("compute", "remote", "RunPod 4090"), ("compute", "remote", None)]


def test_text_stays_here_only_while_labs_runs_the_model_on_this_computer():
    """다른 컴퓨터의 모델도 이 PC 의 주소로 오고, 사람이 언제든 옮긴다. 물을 때마다 Labs 의 지금 답을 따르고 답이 없으면 이 PC 밖이다(D811)."""
    here, moved, stopped = _labs_doc("sound"), _labs_doc("sound: on a rented computer"), _labs_doc("not_ready: stopped")
    entry = {"id": "m", "interface": "api", "api": {"base_url": here["base_url"], "model": here["model_name"]}}
    assert here["endpoint_id"] == moved["endpoint_id"] == stopped["endpoint_id"]
    listed = ("GET", "http://127.0.0.1:47600/published/v1/endpoints")
    for answer, stays in (((200, [here]), True), ((200, [moved]), False), ((200, [stopped]), False), ((200, []), False), ((500, "no"), False), (None, False)):
        transport = _mock_local_transport({listed: answer} if answer else {})
        assert local_models.runs_here(entry, transport=transport) is stays
        assert local_models.model_runs_here(here["endpoint_id"], transport=transport) is stays


@pytest.mark.parametrize("failure, responded, labs_note", [
    (httpx.ConnectError, False, local_models.LABS_OFF),
    (httpx.ReadTimeout, True, local_models.LABS_TIMEOUT),
    (httpx.RemoteProtocolError, True, local_models.LABS_UNREADABLE),
])
def test_model_probe_errors_keep_the_stage_and_drop_transport_details(failure, responded, labs_note):
    def broken(request):
        raise failure("internal diagnostic for " + str(request.url))

    transport = httpx.MockTransport(broken)
    assert local_models._probe_labs_raw(transport=transport) == (False, responded, [], labs_note)
    for ok, models, note in (
        local_models.probe_ollama_models(transport=transport),
        local_models.probe_openai_compat_models("http://localhost:1234/v1", server_kind="lmstudio", transport=transport),
    ):
        assert not ok and not models
        assert note and "internal diagnostic" not in note and "http://" not in note


def test_role_classification_separates_agents_from_specialized_models():
    assert local_models.classify_model_role("local-coder:8b", capabilities=["completion", "tools"]) == "agent"
    assert local_models.classify_model_role("local-reasoner:7b", capabilities=["completion", "tools", "thinking"]) == "agent"
    assert local_models.classify_model_role("nomic-embed-text:latest", capabilities=["embedding"]) == "embedding"
    assert local_models.classify_model_role("bge-m3:latest") == "embedding"
    assert local_models.classify_model_role("whisper-large-v3") == "stt"
    assert local_models.classify_model_role("got-ocr-2") == "ocr_parsing"
    assert local_models.classify_model_role("sdxl-turbo") == "vision"
    assert local_models.classify_model_role("tiny-llm:1.5b", capabilities=["completion"], parameter_size="1.5B") == "utility_text"
    # Nabla Labs descriptor capabilities.role takes precedence
    assert local_models.classify_model_role(
        "custom-model",
        descriptor_caps={"role": "ocr_parsing", "tool_calling": False, "embedding": False},
    ) == "ocr_parsing"


def test_discover_local_servers_detects_ollama_labs_and_ignores_nabla_on_port_8000():
    # Labs 는 계약 그대로의 목록을 낸다 - 판정을 지나는 것 하나와 멈춘 것 하나(D720)
    labs_list = [_labs_doc("sound: highest revision"), _labs_doc("not_ready: stopped")]
    transport = _mock_local_transport({
        ("GET", "http://127.0.0.1:11434/api/tags"): (200, {
            "models": [
                {"name": "local-reasoner:4b", "details": {"parameter_size": "4B", "quantization_level": "Q4_K_M"}},
                {"name": "nomic-embed-text:latest", "details": {"parameter_size": "137M"}},
            ],
        }),
        ("POST", "http://127.0.0.1:11434/api/show#local-reasoner:4b"): (200, {
            "capabilities": ["completion", "tools", "thinking"],
            "details": {"family": "llama", "parameter_size": "4B", "quantization_level": "Q4_K_M"},
            "model_info": {"llama.context_length": 16384},
        }),
        ("POST", "http://127.0.0.1:11434/api/show#nomic-embed-text:latest"): (200, {
            "capabilities": ["embedding"],
            "details": {"family": "nomic-bert", "parameter_size": "137M"},
        }),
        # Port :8000 returning Nabla-like non-OpenAI JSON must NOT be detected as vLLM
        ("GET", "http://127.0.0.1:8000/v1/models"): (200, {"detail": "not vllm"}),
        ("GET", "http://127.0.0.1:47600/published/v1/endpoints"): (200, labs_list),
    })

    out = local_models.discover_local_servers(transport=transport)
    by_kind = {s["kind"]: s for s in out["servers"]}
    assert by_kind["ollama"]["reachable"] is True
    assert by_kind["labs"]["reachable"] is True
    assert by_kind["vllm"]["reachable"] is False  # Nabla Backend on :8000 must not false-match vLLM

    agent_ids = {m["id"] for m in out["agent_models"]}
    non_agent_ids = {m["id"] for m in out["non_agent_models"]}
    assert agent_ids == {"local-reasoner:4b", LABS_OK}
    assert non_agent_ids == {"nomic-embed-text:latest"}                    # 멈춘 Labs endpoint 는 어느 목록에도 오르지 않는다
    assert (by_kind["labs"]["model_count"], by_kind["labs"]["agent_count"]) == (2, 1)
    labs_ok, labs_stopped = out["labs_endpoints"]
    assert labs_ok["id"] == LABS_OK and labs_ok["labs_verdict"] == {"acceptable": True, "reasons": []}
    assert labs_ok["serve_base_url"] == labs_ok["base_url"] == _labs_doc("sound: highest revision")["base_url"]
    assert (labs_ok["supports_tools"], labs_ok["supports_thinking"], labs_ok["context_length"]) == (True, True, 16384)
    assert labs_ok["efforts"] == list(local_models.LOCAL_REASONING_EFFORTS)
    # 적어 두는 이름은 서버와 모델이고, Labs 는 판이 올라가도 같은 이름이다
    assert labs_ok["ref"] == f"labs:{labs_ok['endpoint_id']}" and {m["ref"] for m in out["non_agent_models"]} == {"ollama:nomic-embed-text:latest"}
    assert labs_stopped["id"] == LABS_STOPPED
    assert labs_stopped["labs_verdict"] == {"acceptable": False, "reasons": [{"code": "not_ready", "detail": labs_descriptor.REASONS["not_ready"]}]}
    ollama_agent = next(m for m in out["agent_models"] if m["id"] == "local-reasoner:4b")
    assert ollama_agent["supports_thinking"] is True
    assert ollama_agent["efforts"] == list(local_models.LOCAL_REASONING_EFFORTS)
    embed = next(m for m in out["non_agent_models"] if m["id"] == "nomic-embed-text:latest")
    assert embed["role"] == "embedding" and embed["slot_hint"] == "memory_embeddings"


def test_local_servers_are_asked_together_and_listed_in_a_fixed_order():
    """모두 한꺼번에 묻는다 - 느린 서버 하나가 나머지를 세우지 않는다. 화면의 차례는 답한 차례와 무관하다."""
    import threading

    together = threading.Barrier(6, timeout=10)      # 여섯 포트가 함께 와야 풀린다 - 차례로 물으면 여기서 깨진다

    def handler(req: httpx.Request) -> httpx.Response:
        together.wait()
        raise httpx.ConnectError(f"connection refused: {req.url}")

    out = local_models.discover_local_servers(transport=httpx.MockTransport(handler))
    assert [s["kind"] for s in out["servers"]] == ["ollama", "lmstudio", "llamacpp", "vllm", "labs"]
    assert not any(s["reachable"] for s in out["servers"])


def test_a_closed_port_is_never_asked_over_http(monkeypatch):
    """아무도 듣지 않는 포트에는 HTTP 클라이언트를 세우지 않는다 - Windows 의 그 요청은 제한 시간을 다 쓴다. 듣는 포트만 묻는다."""
    from backend import loopback_ports

    checked = []
    monkeypatch.setattr(loopback_ports, "nobody_listens", lambda host, port: checked.append((host, port)) or True)
    monkeypatch.setattr(local_models.httpx, "Client", lambda **kw: pytest.fail("a closed port was asked over HTTP"))
    out = local_models.discover_local_servers()
    assert sorted(checked) == [("127.0.0.1", p) for p in (1234, 8000, 8080, 9931, 11434, 47600)]
    assert [s["error"] for s in out["servers"]] == [f"Nothing is listening on port {p}" for p in (11434, 1234, 8080, 8000, 47600)]
    labs = out["servers"][-1]
    assert labs["responded"] is False and out["labs_error"] is None          # 꺼진 Labs 는 오류가 아니다


@pytest.mark.parametrize("url,label", [
    ("http://localhost:11434/v1/", "Ollama"), ("http://127.0.0.1:1234/v1", "LM Studio"), ("http://127.0.0.1:9931/v1", "llama.cpp"),
    ("http://127.0.0.1:8000/v1", "vLLM"), ("http://127.0.0.1:47600/serve/ep_0123456789abcdef@r2/v1", "Labs"), ("http://127.0.0.1:5001/v1", "The model server"),
])
def test_a_server_is_called_by_its_name(url, label):
    assert local_models.server_label(url) == label


@pytest.mark.parametrize("port", [8080, 9931])
def test_llama_cpp_is_found_on_its_old_and_its_new_default_port(port):
    url = f"http://127.0.0.1:{port}/v1"
    transport = _mock_local_transport({("GET", f"{url}/models"): (200, {"object": "list", "data": [{"id": "local-coder"}]})})
    out = local_models.discover_local_servers(transport=transport)
    [row] = [s for s in out["servers"] if s["kind"] == "llamacpp"]
    assert (row["reachable"], row["base_url"], row["model_count"]) == (True, url, 1)
    assert [(m["id"], m["base_url"]) for m in out["agent_models"]] == [("local-coder", url)]


def test_a_labs_model_carries_the_name_and_words_written_in_labs():
    """이름 · 쓰임 · 지시문은 등록 창을 채우는 글이다. 남이 쓴 글이므로 보이지 않는 글자는 뺀다."""
    named, unnamed = _labs_doc("sound: highest revision"), _labs_doc("sound: highest revision")
    named["use"] = {"kind": "tool", "title": "Ticket\n sorter\u202e", "summary": "Sorts\ta message.\u200b",
                    "instructions": "Sort the message.\r\nAnswer with one code.\x07"}
    unnamed.pop("use", None)
    rows = local_models.parse_labs_endpoints_payload(json.dumps([named, unnamed]).encode())
    assert [r["labs_verdict"]["acceptable"] for r in rows] == [True, True]       # `use` 는 digest 밖이라 판정을 바꾸지 않는다
    assert (rows[0]["display_name"], rows[0]["summary"], rows[0]["instructions"]) == (
        "Ticket sorter", "Sorts a message.", "Sort the message.\nAnswer with one code.")
    assert (rows[1]["display_name"], rows[1]["summary"], rows[1]["instructions"]) == ("cad-qwen-4b", "", "")
    assert [r["use_as"] for r in rows] == ["tool", None]          # 도구로 쓸지 에이전트로 쓸지는 사람이 Labs 에서 정했다
    assert (rows[0]["weights_digest"], rows[0]["base_model"]) == (named["pin"]["weights_digest"], named["pin"]["base_model"])


@pytest.mark.parametrize("role, kind, seen", [
    ("utility_text", "agent", "agent"),              # Labs 의 화면이 "에이전트로는 대화만 한다" 고 알리고 사람이 그래도 골랐다
    ("utility_text", "tool", "utility_text"), ("utility_text", None, "utility_text"),
    ("embedding", "agent", "embedding"), ("ocr_parsing", "agent", "ocr_parsing"),      # 글로 대화하지 못하는 모델은 고른 것과 상관없이 에이전트가 아니다
])
def test_a_labs_model_that_only_talks_is_an_agent_when_labs_says_so(role, kind, seen):
    doc = _labs_doc("sound: highest revision")
    doc["capabilities"] = {**doc["capabilities"], "tool_calling": "none", "role": role}
    doc["use"] = {"kind": kind, "title": "Small writer", "summary": "", "instructions": ""} if kind else None
    [row] = local_models.parse_labs_endpoints_payload(json.dumps([doc]).encode())
    assert (row["role"], row["agent_capable"], row["supports_tools"]) == (seen, seen == "agent", False)


def test_ollama_details_are_read_together_and_stay_with_their_model():
    import threading

    names = [f"local-coder-{i}:8b" for i in range(6)]
    together = threading.Barrier(6, timeout=10)

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": n, "details": {}} for n in names]})
        together.wait()
        name = json.loads(req.content.decode("utf-8"))["name"]
        return httpx.Response(200, json={"capabilities": ["completion", "tools"], "details": {"quantization_level": "Q-" + name}})

    ok, models, err = local_models.probe_ollama_models(transport=httpx.MockTransport(handler))
    assert (ok, err) == (True, None)
    assert [(m["id"], m["quantization"]) for m in models] == [(n, "Q-" + n) for n in names]


def test_a_labs_list_nabla_cannot_read_leaves_labs_unreachable():
    transport = _mock_local_transport({("GET", "http://127.0.0.1:47600/published/v1/endpoints"): (200, {"endpoints": []})})
    assert local_models.probe_labs_endpoints(transport=transport) == (False, [], local_models.LABS_UNREADABLE)
    discovered = local_models.discover_local_servers(transport=transport)
    labs_server = next(s for s in discovered["servers"] if s["kind"] == "labs")
    assert labs_server["reachable"] is False
    assert labs_server["responded"] is True
    assert labs_server["error"] == local_models.LABS_UNREADABLE
    assert discovered["labs_error"] == local_models.LABS_UNREADABLE


def test_discover_does_not_surface_labs_error_when_labs_is_not_running():
    transport = _mock_local_transport({})
    discovered = local_models.discover_local_servers(transport=transport)
    labs_server = next(s for s in discovered["servers"] if s["kind"] == "labs")
    assert labs_server["reachable"] is False
    assert labs_server["responded"] is False
    assert discovered["labs_error"] is None
    assert discovered["policy_note"] == "Models on this computer are free to use."


@pytest.mark.parametrize("exc_cls", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout])
def test_discover_treats_labs_pre_connect_errors_as_not_running(exc_cls):
    """연결을 얻기 전에 나는 ConnectError · ConnectTimeout · PoolTimeout 은 실행 안 됨(responded=False)으로 본다."""
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.port == 47600:
            raise exc_cls(f"not running: {req.url}")
        raise httpx.ConnectError(f"connection refused: {req.url}")

    transport = httpx.MockTransport(handler)
    reachable, responded, rows, err = local_models._probe_labs_raw(transport=transport)
    assert reachable is False
    assert responded is False
    assert rows == []
    assert err is not None

    discovered = local_models.discover_local_servers(transport=transport)
    labs_server = next(s for s in discovered["servers"] if s["kind"] == "labs")
    assert labs_server["reachable"] is False
    assert labs_server["responded"] is False
    assert discovered["labs_error"] is None


@pytest.mark.parametrize("exc_cls", [httpx.ReadTimeout, httpx.WriteTimeout])
def test_discover_surfaces_labs_error_on_post_connect_timeout(exc_cls):
    """연결을 맺은 뒤 제때 송수신하지 못한 ReadTimeout · WriteTimeout 은 responded=True 오류로 드러낸다."""
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.port == 47600:
            raise exc_cls(f"timed out: {req.url}")
        raise httpx.ConnectError(f"connection refused: {req.url}")

    transport = httpx.MockTransport(handler)
    reachable, responded, rows, err = local_models._probe_labs_raw(transport=transport)
    assert (reachable, responded, rows, err) == (False, True, [], "Labs didn't respond in time.")

    discovered = local_models.discover_local_servers(transport=transport)
    labs_server = next(s for s in discovered["servers"] if s["kind"] == "labs")
    assert labs_server["reachable"] is False
    assert labs_server["responded"] is True
    assert labs_server["error"] == "Labs didn't respond in time."
    assert discovered["labs_error"] == "Labs didn't respond in time."


def test_producer_labs_descriptors_with_role_and_embedding_are_accepted_and_classified():
    agent_doc = _labs_doc("sound: producer descriptor with agent role and embedding false")
    embed_doc = _labs_doc("sound: producer descriptor with embedding role")
    transport = _mock_local_transport({
        ("GET", "http://127.0.0.1:47600/published/v1/endpoints"): (200, [agent_doc, embed_doc]),
    })
    discovered = local_models.discover_local_servers(transport=transport)
    assert [m["id"] for m in discovered["agent_models"]] == [agent_doc["model_name"]]
    assert [m["id"] for m in discovered["non_agent_models"]] == [embed_doc["model_name"]]
    assert discovered["non_agent_models"][0]["role"] == "embedding"
    assert discovered["non_agent_models"][0]["slot_hint"] == "memory_embeddings"


def test_labs_discovery_enforces_exact_loopback_origin_host_and_port():
    agent_doc = _labs_doc("sound: producer descriptor with agent role and embedding false")
    ipv6_doc = _labs_doc("sound: IPv6 loopback origin matches IPv6 descriptor")

    # 127.0.0.2 에서 읽은 목록이 127.0.0.1 endpoint 를 승인하면 안 된다
    transport_other_host = _mock_local_transport({
        ("GET", "http://127.0.0.2:47600/published/v1/endpoints"): (200, [agent_doc]),
    })
    out_other = local_models.discover_local_servers(labs_url="http://127.0.0.2:47600", transport=transport_other_host)
    assert out_other["agent_models"] == []
    assert [r["code"] for r in out_other["labs_endpoints"][0]["labs_verdict"]["reasons"]] == [
        "front_mismatch",
        "path_mismatch",
    ]

    # [::1]:47600 은 [::1]:47600 descriptor 만 승인하고 127.0.0.1 descriptor 는 거절한다
    transport_ipv6 = _mock_local_transport({
        ("GET", "http://[::1]:47600/published/v1/endpoints"): (200, [ipv6_doc, agent_doc]),
    })
    out_ipv6 = local_models.discover_local_servers(labs_url="http://[::1]:47600", transport=transport_ipv6)
    assert [m["base_url"] for m in out_ipv6["agent_models"]] == [ipv6_doc["base_url"]]
    assert out_ipv6["labs_endpoints"][0]["labs_verdict"]["acceptable"] is True
    assert out_ipv6["labs_endpoints"][1]["labs_verdict"]["acceptable"] is False


def test_a_connected_labs_model_that_no_longer_passes_is_unavailable_with_the_reason():
    stopped = _labs_doc("not_ready: stopped")
    transport = _mock_local_transport({("GET", "http://127.0.0.1:47600/published/v1/endpoints"): (200, [stopped])})
    assert local_models.installed_model_check(stopped["base_url"], LABS_STOPPED, transport=transport) == (
        False, labs_descriptor.REASONS["not_ready"], None)


def test_stored_labs_availability_never_matches_another_endpoint_with_same_model_name(monkeypatch):
    """저장된 serve_base_url 이 발행 목록에서 사라졌을 때 같은 model_name 을 가진 다른 endpoint 로 폴백하지 않는다."""
    other_ep = _labs_doc("sound: producer descriptor with agent role and embedding false")
    stored_url = "http://127.0.0.1:47600/serve/ep_9999999999999999@r7/v1"
    assert other_ep["base_url"] != stored_url

    transport = _mock_local_transport({
        ("GET", "http://127.0.0.1:47600/published/v1/endpoints"): (200, [other_ep]),
    })
    present, reason, detail = local_models.installed_model_check(stored_url, other_ep["model_name"], transport=transport)
    assert (present, detail, reason) == (False, None, local_models.LABS_OFF)

    availability.clear_cache()
    monkeypatch.setattr(availability, "_probe_port", lambda _url: True)
    real_check = local_models.installed_model_check
    monkeypatch.setattr(local_models, "installed_model_check",
                        lambda base_url, target_model, **kw: real_check(base_url, target_model, transport=transport))
    entry = {
        "id": "labs-stale-url",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": stored_url, "api_key_env": None, "model": other_ep["model_name"]},
    }
    ok, avail_reason = availability._check_api(entry)
    assert (ok, avail_reason) == (False, local_models.LABS_OFF)


def test_stored_labs_availability_never_falls_back_to_models_on_publish_read_failure(monkeypatch):
    """발행 목록 읽기가 실패하면 `/serve/.../v1/models` 로 폴백하지 않고 LABS_UNREADABLE 로 미가용을 돌려준다."""
    stored_url = "http://127.0.0.1:47600/serve/ep_0123456789abcdef@r7/v1"
    seen_paths: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_paths.append(req.url.path)
        if req.url.path == "/published/v1/endpoints":
            return httpx.Response(200, json={"endpoints": []})
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"object": "list", "data": [{"id": "cad-qwen-4b@r7"}]})
        raise httpx.ConnectError(f"unexpected: {req.url}")

    transport = httpx.MockTransport(handler)
    present, reason, detail = local_models.installed_model_check(stored_url, "cad-qwen-4b@r7", transport=transport)
    assert present is False and detail is None and reason == local_models.LABS_UNREADABLE
    assert seen_paths == ["/published/v1/endpoints"]  # `/models` 는 절대 부르지 않는다
    assert local_models.labs_row_connectable({"server_kind": "labs", "id": "cad-qwen-4b@r7"}) is False

    availability.clear_cache()
    monkeypatch.setattr(availability, "_probe_port", lambda _url: True)
    real_check = local_models.installed_model_check
    monkeypatch.setattr(local_models, "installed_model_check",
                        lambda base_url, target_model, **kw: real_check(base_url, target_model, transport=transport))
    entry = {
        "id": "labs-unreadable",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": stored_url, "api_key_env": None, "model": "cad-qwen-4b@r7"},
    }
    ok, avail_reason = availability._check_api(entry)
    assert ok is False and avail_reason == local_models.LABS_UNREADABLE


def test_stored_labs_availability_enforces_live_judge_across_key_env_cache_and_display_only(monkeypatch):
    """저장된 Labs 연결은 api_key_env · 15초 가용성 캐시 · display_only 어느 경로에서도 판정을 건너뛰지 않는다(D720)."""
    ok_doc = _labs_doc("sound: producer descriptor with agent role and embedding false")
    state = {"mode": "ok"}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/published/v1/endpoints":
            if state["mode"] == "ok":
                return httpx.Response(200, json=[ok_doc])
            return httpx.Response(200, json={"endpoints": []})
        raise httpx.ConnectError(f"unexpected: {req.url}")

    transport = httpx.MockTransport(handler)
    availability.clear_cache()
    monkeypatch.setattr(availability, "_probe_port", lambda _url: True)
    real_check = local_models.installed_model_check
    monkeypatch.setattr(
        local_models,
        "installed_model_check",
        lambda base_url, target_model, **kw: real_check(base_url, target_model, transport=transport),
    )

    # 1) api_key_env 가 채워져 있어도 "API available" 로 단축하지 않고 실시간 descriptor 판정을 실행한다
    monkeypatch.setenv("LABS_TEST_KEY_ENV", "placeholder")
    keyed_entry = {
        "id": "labs-with-key",
        "interface": "api",
        "provider": "external",
        "api": {
            "format": "openai_compat",
            "base_url": ok_doc["base_url"],
            "api_key_env": "LABS_TEST_KEY_ENV",
            "model": ok_doc["model_name"],
        },
    }
    state["mode"] = "unreadable"
    assert availability._check_api(keyed_entry) == (False, local_models.LABS_UNREADABLE)
    assert availability.check_availability(keyed_entry) == (False, local_models.LABS_UNREADABLE)
    state["mode"] = "ok"
    ok_keyed, reason_keyed = availability.check_availability(keyed_entry)
    assert ok_keyed is False and "API key" in reason_keyed

    # 2) 성공 뒤 발행 목록이 읽히지 않게 바뀌면 15초 캐시 만료를 기다리지 않고 곧바로 실패한다
    entry = {
        "id": "labs-live",
        "interface": "api",
        "provider": "external",
        "api": {
            "format": "openai_compat",
            "base_url": ok_doc["base_url"],
            "api_key_env": None,
            "model": ok_doc["model_name"],
        },
    }
    state["mode"] = "ok"
    assert availability.check_availability(entry) == (True, "Local API available")
    state["mode"] = "unreadable"
    assert availability.check_availability(entry) == (False, local_models.LABS_UNREADABLE)

    # 3) display_only(display_reads) 경로에서도 포트 응답만으로 통과시키지 않고 실시간 판정을 실행한다
    state["mode"] = "ok"
    with availability.display_reads():
        assert availability.check_availability(entry) == (True, "Local API available")
        state["mode"] = "unreadable"
        assert availability.check_availability(entry) == (False, local_models.LABS_UNREADABLE)
        assert availability._check_api(entry) == (False, local_models.LABS_UNREADABLE)


def test_is_labs_endpoint_url_does_not_misclassify_generic_local_serve_paths():
    """일반 로컬 OpenAI 호환 서버의 `/serve/inference/v1` 는 Labs 계약 경로로 오인하지 않고 `/models` 로 조회한다(D720)."""
    for non_labs in (
        "http://127.0.0.1:18080/serve/inference/v1",
        "http://127.0.0.1:18080/serve/v1",
        "http://127.0.0.1:18080/published/custom/v1",
        "http://127.0.0.1:47600/serve/ep_0123456789abcdef@r0/v1",
        "http://127.0.0.1:47600/serve/ep_0123456789abcdef@r1000000000/v1",
        "http://127.0.0.1:47600/serve/ep_0123456789abcdef@r7/v1/extra",
    ):
        assert local_models.is_labs_endpoint_url(non_labs) is False
        assert local_models.is_labs_serve_url(non_labs) is False

    for serve_url in (
        "http://127.0.0.1:47600/serve/ep_0123456789abcdef@r7/v1",
        "http://127.0.0.1:47600/serve/ep_0123456789abcdef@r999999999/v1/",
    ):
        assert local_models.is_labs_endpoint_url(serve_url) is True
        assert local_models.is_labs_serve_url(serve_url) is True

    for pub_url in (
        "http://127.0.0.1:47600/published/v1/endpoints",
        "http://127.0.0.1:47600/published/v1/endpoints/ep_0123456789abcdef",
    ):
        assert local_models.is_labs_endpoint_url(pub_url) is True
        assert local_models.is_labs_serve_url(pub_url) is False

    seen_paths: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_paths.append(req.url.path)
        if req.url.path == "/serve/inference/v1/models":
            return httpx.Response(200, json={"object": "list", "data": [{"id": "generic-coder-7b"}]})
        raise httpx.ConnectError(f"not found: {req.url}")

    transport = httpx.MockTransport(handler)
    ok, models, err = local_models.list_models_for_endpoint("http://127.0.0.1:18080/serve/inference/v1", transport=transport)
    assert ok is True and err is None and [m["id"] for m in models] == ["generic-coder-7b"]
    present, reason, detail = local_models.installed_model_check(
        "http://127.0.0.1:18080/serve/inference/v1", "generic-coder-7b", transport=transport
    )
    assert present is True and reason == "" and detail is not None and detail["id"] == "generic-coder-7b"
    assert "/published/v1/endpoints" not in seen_paths
    assert "/serve/inference/v1/models" in seen_paths


def test_malformed_api_base_url_is_rejected_on_save_and_never_crashes_enrich_models(monkeypatch):
    """잘못된 형식의 api.base_url 은 저장 검증에서 거부되고, 이미 저장돼 있더라도 enrich_models 전체를 깨지 않고 그 모델만 미가용으로 표시한다(D720)."""
    malformed_urls = (
        "http://[::1",
        "http://127.0.0.1:notaport/v1",
        "http://127.0.0.1:99999/serve/ep_0123456789abcdef@r7/v1",
        "http://",
        "http://127.0.0.1:11434/v1 with-space",
        "http://bad..host/v1",
        "http://.leading/v1",
        f"http://{'a' * 64}.example/v1",
        "http://xn--.example/v1",
        "http://☃.example/v1",
    )
    for bad in malformed_urls:
        assert local_models.is_labs_endpoint_url(bad) is False
        assert local_models.is_labs_serve_url(bad) is False
        assert local_models.is_loopback_url(bad) is False
        assert local_models.parse_url(bad) is None
        assert availability._probe_port(bad) is False
        assert isinstance(local_models.ipv4_loopback_url(bad), str)
        assert isinstance(local_models.normalize_labs_root(bad), str)
        ok_list, rows, _ = local_models.list_models_for_endpoint(bad)
        assert ok_list is False and rows == []

        entry = {
            "id": "bad-api-url",
            "interface": "api",
            "provider": "external",
            "api": {"format": "openai_compat", "base_url": bad, "api_key_env": None, "model": "m"},
            "submodels": ["m"],
        }
        errs = storage.validate_model_entry(entry)
        assert any("api.base_url" in e for e in errs), f"expected api.base_url error for {bad!r}, got {errs}"

    # 정상 URL(IPv4 · 끝점 IPv4 · IPv6 · localhost · 하이픈 포함 ASCII · 유효 IDNA 2008)은 저장 검증을 그대로 통과한다
    eszett_32 = f"https://{'ß' * 32}.example/v1"
    for good in (
        "http://127.0.0.1:11434/v1",
        "http://127.0.0.1./v1",
        "http://localhost:11434/v1",
        "https://api.openai.com/v1",
        "https://ai--worker.example/v1",
        "https://münchen.example/v1",
        eszett_32,
        "http://[::1]:47600/serve/ep_0123456789abcdef@r7/v1",
    ):
        valid_entry = {
            "id": "good-api-url",
            "interface": "api",
            "provider": "external",
            "api": {"format": "openai_compat", "base_url": good, "api_key_env": None, "model": "m"},
            "submodels": ["m"],
        }
        assert storage.validate_model_entry(valid_entry) == []
        assert local_models.parse_url(good) is not None

    # 이미 저장된 잘못된 URL(IDNA 빈 라벨 `http://bad..host/v1` · `xn--` · `☃.example` 포함)이 섞여 있어도
    # enrich_models 는 예외 없이 완료되고 정상 모델(유효 ASCII/IDNA 2008 포함)은 가용으로 남는다
    availability.clear_cache()
    monkeypatch.setenv("TEST_GOOD_API_KEY", "placeholder")
    monkeypatch.setattr(availability, "load_env", lambda: None)
    bad_ipv6 = {
        "id": "stored-bad-ipv6",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": "http://[::1", "api_key_env": None, "model": "m"},
        "submodels": ["m"],
    }
    bad_idna = {
        "id": "stored-bad-idna",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": "http://bad..host/v1", "api_key_env": None, "model": "m"},
        "submodels": ["m"],
    }
    bad_idna_keyed = {
        "id": "stored-bad-idna-keyed",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": "http://bad..host/v1", "api_key_env": "TEST_GOOD_API_KEY", "model": "m"},
        "submodels": ["m"],
    }
    bad_leading_keyed = {
        "id": "stored-bad-leading",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": "http://.leading/v1", "api_key_env": "TEST_GOOD_API_KEY", "model": "m"},
        "submodels": ["m"],
    }
    bad_long_label_keyed = {
        "id": "stored-bad-long-label",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": f"http://{'a' * 64}.example/v1", "api_key_env": "TEST_GOOD_API_KEY", "model": "m"},
        "submodels": ["m"],
    }
    bad_punycode_keyed = {
        "id": "stored-bad-punycode",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": "http://xn--.example/v1", "api_key_env": "TEST_GOOD_API_KEY", "model": "m"},
        "submodels": ["m"],
    }
    bad_snowman_keyed = {
        "id": "stored-bad-snowman",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": "http://☃.example/v1", "api_key_env": "TEST_GOOD_API_KEY", "model": "m"},
        "submodels": ["m"],
    }
    bad_port_keyed = {
        "id": "stored-bad-port",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": "http://127.0.0.1:notaport/v1", "api_key_env": "TEST_GOOD_API_KEY", "model": "m"},
        "submodels": ["m"],
    }
    healthy = {
        "id": "stored-healthy",
        "interface": "api",
        "provider": "openai",
        "api": {"format": "openai_compat", "base_url": "https://api.openai.com/v1", "api_key_env": "TEST_GOOD_API_KEY", "model": "gpt-4o-mini"},
        "submodels": ["gpt-4o-mini"],
    }
    healthy_hyphen = {
        "id": "stored-healthy-hyphen",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": "https://ai--worker.example/v1", "api_key_env": "TEST_GOOD_API_KEY", "model": "m"},
        "submodels": ["m"],
    }
    healthy_idna2008 = {
        "id": "stored-healthy-idna2008",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": eszett_32, "api_key_env": "TEST_GOOD_API_KEY", "model": "m"},
        "submodels": ["m"],
    }
    enriched = {
        row["id"]: row
        for row in availability.enrich_models(
            [
                bad_ipv6,
                bad_idna,
                bad_idna_keyed,
                bad_leading_keyed,
                bad_long_label_keyed,
                bad_punycode_keyed,
                bad_snowman_keyed,
                bad_port_keyed,
                healthy,
                healthy_hyphen,
                healthy_idna2008,
            ]
        )
    }
    for bad_id in (
        "stored-bad-ipv6",
        "stored-bad-idna",
        "stored-bad-idna-keyed",
        "stored-bad-leading",
        "stored-bad-long-label",
        "stored-bad-punycode",
        "stored-bad-snowman",
        "stored-bad-port",
    ):
        assert enriched[bad_id]["available"] is False
        assert "base_url" in enriched[bad_id]["availability_reason"]
    assert enriched["stored-healthy"]["available"] is True
    assert enriched["stored-healthy-hyphen"]["available"] is True
    assert enriched["stored-healthy-idna2008"]["available"] is True


def test_model_refresh_keeps_single_labs_model_and_rejects_refused_endpoint(tmp_path, monkeypatch):
    """저장된 Labs 에이전트 새로 고침은 그 serve_base_url 의 단일 모델만 갱신하고, 판정을 잃은 endpoint 는 거부한다."""
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    reg_dir = tmp_path / "registry"
    reg_dir.mkdir(parents=True, exist_ok=True)
    ok_doc = _labs_doc("sound: producer descriptor with agent role and embedding false")
    other_doc = _labs_doc("sound: highest revision")
    stopped_doc = _labs_doc("not_ready: stopped")

    entry = {
        "id": "labs-agent",
        "source": "user",
        "interface": "api",
        "provider": "external",
        "tier": "mid",
        "api": {"format": "openai_compat", "base_url": ok_doc["base_url"], "api_key_env": None, "model": ok_doc["model_name"]},
        "submodels": [ok_doc["model_name"]],
        "pricing": {"input_per_mtok": 0, "output_per_mtok": 0, "currency": "USD"},
    }
    (reg_dir / "models.json").write_text(json.dumps([entry]), encoding="utf-8")

    # 발행 목록에 두 endpoint 가 있어도 이 serve_base_url 의 단일 모델만 submodels 로 갱신된다
    t_two = _mock_local_transport({
        ("GET", "http://127.0.0.1:47600/published/v1/endpoints"): (200, [ok_doc, other_doc]),
    })
    real_list = local_models.list_models_for_endpoint
    monkeypatch.setattr(local_models, "list_models_for_endpoint",
                        lambda url, **kw: real_list(url, transport=t_two))
    res = model_refresh.refresh_entry(entry)
    assert res["ok"] is True and res["written"] is True
    assert res["submodels"] == [ok_doc["model_name"]]

    # 같은 serve_base_url 의 endpoint 가 멈추면 새로 고침은 실패하고 판정 까닭을 돌려준다
    t_stopped = _mock_local_transport({
        ("GET", "http://127.0.0.1:47600/published/v1/endpoints"): (200, [stopped_doc]),
    })
    monkeypatch.setattr(local_models, "list_models_for_endpoint",
                        lambda url, **kw: real_list(url, transport=t_stopped))
    res_stopped = model_refresh.refresh_entry(entry)
    assert res_stopped["ok"] is False and res_stopped["written"] is False
    assert res_stopped["reason"] == labs_descriptor.REASONS["not_ready"]


def test_providers_api_filters_non_agent_models_and_enforces_loopback(monkeypatch):
    monkeypatch.setattr(providers_api, "_resolve", lambda host, port: ["127.0.0.1"] if host in ("127.0.0.1", "localhost") else ["203.0.113.9"])
    transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            json={
                "object": "list",
                "data": [
                    {"id": "local-coder:7b"},
                    {"id": "nomic-embed-text:latest"},
                    {"id": "whisper-large-v3"},
                ],
            },
        )
    )
    out = providers_api.list_models("lmstudio", role="agent", transport=transport)
    assert out["ok"] is True
    assert out["models"] == ["local-coder:7b"]
    assert {m["id"] for m in out["excluded_non_agent"]} == {"nomic-embed-text:latest", "whisper-large-v3"}

    for pid in ("lmstudio", "llamacpp", "vllm"):
        with pytest.raises(ValueError, match="loopback"):
            providers_api.list_models(pid, base_url="http://remote.example.test:1234/v1", transport=transport)


def test_availability_checks_installed_model_and_rejects_missing_or_embedding(monkeypatch):
    availability.clear_cache()
    monkeypatch.setattr(availability, "_probe_port", lambda _url: True)
    monkeypatch.setattr(
        local_models,
        "installed_model_check",
        lambda base_url, target_model, **kw: (
            (False, f"Model '{target_model}' is not installed on the local server", None)
            if target_model == "missing-model:latest"
            else (True, "", {"id": target_model, "role": "embedding", "agent_capable": False})
            if target_model == "nomic-embed-text:latest"
            else (True, "", {"id": target_model, "role": "agent", "agent_capable": True})
        ),
    )

    base_entry = {
        "id": "local-test",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": "http://127.0.0.1:11434/v1", "api_key_env": None, "model": "missing-model:latest"},
    }
    ok, reason = availability._check_api(base_entry)
    assert ok is False and "not installed" in reason

    embed_entry = {**base_entry, "api": {**base_entry["api"], "model": "nomic-embed-text:latest"}}
    ok2, reason2 = availability._check_api(embed_entry)
    assert ok2 is False and "embedding" in reason2

    good_entry = {**base_entry, "api": {**base_entry["api"], "model": "local-coder:7b"}}
    ok3, _ = availability._check_api(good_entry)
    assert ok3 is True


def test_model_refresh_syncs_local_api_models_and_efforts(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    reg_dir = tmp_path / "registry"
    reg_dir.mkdir(parents=True, exist_ok=True)
    entry = {
        "id": "ollama-local",
        "source": "user",
        "interface": "api",
        "provider": "external",
        "tier": "mid",
        "api": {"format": "openai_compat", "base_url": "http://127.0.0.1:11434/v1", "api_key_env": None, "model": "local-coder:7b"},
        "submodels": ["local-coder:7b"],
        "pricing": {"input_per_mtok": 0, "output_per_mtok": 0, "currency": "USD"},
    }
    (reg_dir / "models.json").write_text(json.dumps([entry]), encoding="utf-8")

    assert model_refresh.source_for(entry) == model_refresh.SOURCE_LOCAL_API

    monkeypatch.setattr(
        local_models,
        "list_models_for_endpoint",
        lambda _url, **kw: (
            True,
            [
                {"id": "local-coder:7b", "role": "agent", "agent_capable": True, "efforts": []},
                {"id": "local-reasoner:4b", "role": "agent", "agent_capable": True, "efforts": ["none", "low", "medium", "high"]},
                {"id": "nomic-embed-text:latest", "role": "embedding", "agent_capable": False, "efforts": []},
            ],
            None,
        ),
    )

    res = model_refresh.refresh_entry(entry)
    assert res["ok"] is True and res["written"] is True
    assert res["submodels"] == ["local-coder:7b", "local-reasoner:4b"]
    assert res["excluded_non_agent"] == ["nomic-embed-text:latest"]
    saved = json.loads((reg_dir / "models.json").read_text(encoding="utf-8"))[0]
    assert saved["submodels"] == ["local-coder:7b", "local-reasoner:4b"]
    assert saved["submodel_efforts"] == {"local-reasoner:4b": ["none", "low", "medium", "high"]}


def test_local_thinking_model_supports_and_forwards_reasoning_effort():
    entry = {
        "id": "local-reasoner",
        "interface": "api",
        "provider": "external",
        "capabilities": ["completion", "tools", "thinking"],
        "api": {"format": "openai_compat", "base_url": "http://127.0.0.1:11434/v1", "api_key_env": None, "model": "local-reasoner:4b"},
    }
    assert single.supported_efforts(entry) == list(single.EFFORTS)

    adapter = OpenAICompatAdapter(entry)
    body = adapter._body("local-reasoner:4b", [{"role": "user", "content": "hi"}], {"effort": "high"}, tools=[], json_mode=False)
    assert body["reasoning_effort"] == "high"

    # Plain local model without thinking capability must NOT send reasoning_effort
    plain = {
        "id": "local-plain",
        "interface": "api",
        "provider": "external",
        "api": {"format": "openai_compat", "base_url": "http://127.0.0.1:11434/v1", "api_key_env": None, "model": "plain:3b"},
    }
    assert single.supported_efforts(plain) == []
    plain_adapter = OpenAICompatAdapter(plain)
    plain_body = plain_adapter._body("plain:3b", [{"role": "user", "content": "hi"}], {"effort": "high"}, tools=[], json_mode=False)
    assert "reasoning_effort" not in plain_body


def test_the_installed_model_check_dials_localhost_over_ipv4_with_a_short_timeout(monkeypatch):
    """`localhost` 를 IPv4 로 부른다 - Windows 는 닫힌 `::1` 을 거절하는 데 2초쯤 써 목록 · 실행 준비가 그만큼 막혔다. 가용성은 짧은 상한으로 묻는다."""
    seen, shown = [], []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.url.host, req.url.path))
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": n, "model": n, "details": {}} for n in ("llama3:8b", "qwen3:14b", "phi4:14b")]})
        if req.url.path == "/api/show":
            shown.append(json.loads(req.content.decode("utf-8"))["name"])
            return httpx.Response(200, json={"capabilities": ["completion", "tools"], "details": {}})
        raise httpx.ConnectError("refused")

    present, _, detail = local_models.installed_model_check("http://localhost:11434/v1", "qwen3:14b", transport=httpx.MockTransport(handler))
    assert present is True and detail["id"] == "qwen3:14b"
    assert seen and all(host == "127.0.0.1" for host, _ in seen)
    assert shown == ["qwen3:14b"]                                         # 그 모델만 보강한다 - 설치된 모델 수만큼 묻지 않는다
    assert local_models.ipv4_loopback_url("http://localhost/v1") == "http://127.0.0.1/v1"
    assert local_models.ipv4_loopback_url("http://[::1]:1234/v1") == "http://[::1]:1234/v1"

    availability.clear_cache()
    monkeypatch.setattr(availability, "_probe_port", lambda _url: True)
    asked = {}
    monkeypatch.setattr(local_models, "installed_model_check",
                        lambda base_url, target_model, **kw: asked.update(kw) or (None, "", None))
    entry = {"id": "local-test", "interface": "api", "provider": "external",
             "api": {"format": "openai_compat", "base_url": "http://localhost:11434/v1", "api_key_env": None, "model": "qwen3:14b"}}
    assert availability._check_api(entry) == (True, "Local API available")
    assert asked["timeout"] == availability.INSTALLED_CHECK_TIMEOUT <= 1


@pytest.mark.parametrize("base, trusts_env", [("http://127.0.0.1:11434/v1", False), ("http://localhost:1234/v1", False),
                                              ("https://api.openai.com/v1", True)])
def test_local_model_calls_never_go_through_an_environment_proxy(monkeypatch, base, trusts_env):
    """`HTTP(S)_PROXY` 가 있고 `NO_PROXY` 에 루프백이 없어도 로컬 모델의 프롬프트는 프록시로 나가지 않는다. 원격 API 는 환경 프록시를 그대로 따른다."""
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    adapter = OpenAICompatAdapter({"id": "m", "interface": "api", "api": {"format": "openai_compat", "base_url": base, "model": "m"}})
    assert adapter._client(5.0).trust_env is trusts_env
