"""기억의 임베딩 - 종량 · 모름 제공자를 소스에서 닫는다 (Nebula N1 design §6.8 「기억의 임베딩」, 밀폐 · `embeddings.TRANSPORT` 의 `MockTransport` 호출 수).

임베딩은 run 이 아니어서 시작 문이 닿지 않는데 기억의 검색 · 쓰기와 기동 backfill 이 직접 HTTP 를 보낸다. 닫지 않으면 모델 run 의 하루 상한(5 USD)과 따로 지출한다. 그래서 `selection()` 이
루프백이 아닌 `openai` 호환 제공자(OpenAI · OpenRouter · 게이트웨이)를 꺼짐과 까닭으로 돌려주고, 저장소 · 기동의 `opted_in()` · 설정 상태가 모두 거기를 지난다. 로컬 제공자(`ollama` ·
루프백 호환 서버)는 그대로다. 이 파일은 마커 `spend_gate` 를 달아 `tests/conftest.py` 의 `_hermetic_spend_gate` 봉인을 받지 않는다(닫힘을 켠 채로 둔다 - 시험의 기본은 꺼짐이다).
"""
from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest

from backend.memory import embeddings
from backend.memory import settings as memory_settings
from backend.memory.models import Caller, SearchQuery, SemanticUnavailable, WriteRequest
from backend.memory.store import MemoryStore

pytestmark = pytest.mark.spend_gate  # 비용 문을 재는 파일 - 시험의 기본은 문이 잠들어 있다(tests/conftest.py `_hermetic_spend_gate`)

KEY = "sk-test-" + "z" * 24
ENV_NAMES = (embeddings.ENV_PROVIDER, embeddings.ENV_MODEL, embeddings.ENV_BASE_URL, embeddings.ENV_KEY_ENV, "OPENAI_API_KEY", "OPENROUTER_API_KEY")
HUMAN = Caller()
PAID_URL = "https://embeddings.example.test/v1"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    assert embeddings.CLOSE_PAID_PROVIDERS is True                       # 이 파일은 닫힘을 켠 채로 잰다(제품의 기본)


class Endpoint:
    """임베딩 끝점 - 받은 요청을 세고 입력마다 작은 단위 벡터를 돌려준다."""

    def __init__(self):
        self.calls: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.calls.append(body)
        data = [{"object": "embedding", "index": i, "embedding": [1.0, 0.0, 0.0, 0.0]} for i, _ in enumerate(body["input"])]
        return httpx.Response(200, json={"object": "list", "model": body["model"], "data": data})


@pytest.fixture
def endpoint(monkeypatch):
    sink = Endpoint()
    monkeypatch.setattr(embeddings, "TRANSPORT", httpx.MockTransport(sink))
    return sink


def choose(monkeypatch, provider="openai", base=PAID_URL, key=KEY):
    monkeypatch.setenv(embeddings.ENV_PROVIDER, provider)
    if base:
        monkeypatch.setenv(embeddings.ENV_BASE_URL, base)
    if key:
        monkeypatch.setenv("OPENAI_API_KEY", key)


# ═══ 제공자 선택 ═══════════════════════════════════════════════════════════
def test_a_remote_openai_compatible_provider_is_closed_with_a_reason_and_is_not_opted_in(monkeypatch):
    choose(monkeypatch)
    sel = embeddings.selection()
    assert sel.closed is True and sel.embedder is None and sel.opted_in is False and sel.reason == embeddings.PAID_CLOSED_REASON
    assert not embeddings.opted_in() and embeddings.configured() is None
    assert sel.provider == "openai" and sel.base_url == PAID_URL                                # 고른 제공자는 그대로 보인다
    shown = sel.describe()
    assert shown["enabled"] is False and shown["paused"] is True and shown["reason"] == "Paid embedding providers are paused by the daily spend cap"
    assert KEY not in json.dumps(shown) + repr(sel)


@pytest.mark.parametrize("base", ["https://api.openai.com/v1", "https://openrouter.ai/api/v1", "https://gateway.example.test/v1"])
def test_every_non_loopback_openai_compatible_address_is_metered(monkeypatch, base):
    choose(monkeypatch, base=base)
    assert embeddings.selection().closed is True


def test_the_closure_does_not_need_a_key(monkeypatch):
    choose(monkeypatch, key=None)
    sel = embeddings.selection()
    assert sel.closed and sel.reason == embeddings.PAID_CLOSED_REASON                           # 키가 없다는 말보다 닫힘이 먼저다 - 키를 넣어도 열리지 않는다


@pytest.mark.parametrize("key_env", ["NOTIFY_SLACK_WEBHOOK", "not a name", "NABLA_API_TOKEN"])
def test_a_key_env_that_is_not_a_key_keeps_its_own_reason_before_the_closure(monkeypatch, key_env):
    """키 이름 검사(웹훅 주소 · 비밀이 끝점의 Bearer 로 나가지 않게)는 닫힘보다 앞이다 - 틀린 설정의 까닭을 닫힘이 가리지 않는다."""
    choose(monkeypatch)
    monkeypatch.setenv(embeddings.ENV_KEY_ENV, key_env)
    sel = embeddings.selection()
    assert sel.closed is False and "not one of Nabla's own credentials" in (sel.reason or "") and sel.embedder is None


@pytest.mark.parametrize("provider,base", [("openai", "http://127.0.0.1:1234/v1"), ("openai", "http://localhost:8080/v1"), ("openai", "http://[::1]:1234/v1"),
                                           ("ollama", None)])
def test_local_providers_stay_open(monkeypatch, provider, base):
    choose(monkeypatch, provider=provider, base=base, key=None)
    sel = embeddings.selection()
    assert sel.closed is False and sel.embedder is not None and sel.opted_in and embeddings.opted_in()
    assert "paused" not in sel.describe()


def test_a_remote_ollama_address_is_not_the_paid_gate_s_business(monkeypatch):
    """`ollama` 제공자는 OpenAI 호환이 아니다 - 주소가 원격이어도 이 문의 대상(종량 호환 끝점)이 아니다(주소 규칙은 제공자 쪽이 따로 지킨다)."""
    monkeypatch.setenv(embeddings.ENV_PROVIDER, "ollama")
    monkeypatch.setenv(embeddings.ENV_BASE_URL, "http://127.0.0.1:11500")
    assert embeddings.selection().closed is False


def test_the_switch_off_restores_the_provider_exactly_as_before(monkeypatch):
    choose(monkeypatch)
    monkeypatch.setattr(embeddings, "CLOSE_PAID_PROVIDERS", False)
    sel = embeddings.selection()
    assert sel.closed is False and isinstance(sel.embedder, embeddings.OpenAIEmbedder) and sel.opted_in


def test_the_labs_closure_still_wins_over_everything(monkeypatch):
    choose(monkeypatch)
    monkeypatch.setattr(embeddings, "CLOSED_REASON", "closed by the lab")
    sel = embeddings.selection()
    assert sel.provider == embeddings.NONE and sel.reason == "closed by the lab" and not sel.closed


def test_a_malformed_address_keeps_its_own_reason_rather_than_the_closure(monkeypatch):
    choose(monkeypatch, base=PAID_URL + "?tenant=x")                                             # 질의가 든 바탕 주소는 설정 오류다 - 주소 규칙이 먼저 거절한다
    sel = embeddings.selection()
    assert sel.closed is False and sel.embedder is None and "query string" in sel.reason
    choose(monkeypatch, base="https://user:pw@embeddings.example.test/v1")                       # 자격이 든 주소도 닫히지만 상태에는 자격이 보이지 않는다
    shown = embeddings.selection().describe()
    assert shown["paused"] is True and "pw" not in json.dumps(shown) and "user" not in json.dumps(shown)


# ═══ 저장소 ═════════════════════════════════════════════════════════════════
def store(clock):
    return MemoryStore(clock=clock, decay_every=0, closed_tasks=dict, closed_tasks_ttl=0)


def write(s, body):
    return s.write(HUMAN, WriteRequest(body=body, scope="personal"))


def bodies(result):
    return [r["body"] for r in result["results"]]


@pytest.mark.parametrize("base", [None, PAID_URL])
def test_a_closed_provider_sends_no_http_for_writes_searches_or_backfill_and_keyword_search_still_works(memdb, clock, monkeypatch, endpoint, base):
    choose(monkeypatch, base=base)
    s = store(clock)
    saved = write(s, "Reports go to the ops channel.")
    write(s, "The deploy window is Friday afternoon.")
    assert saved["status"] == "confirmed" and endpoint.calls == []                              # 저장은 된다 - 벡터만 없다
    hybrid = s.search(HUMAN, SearchQuery(query="ops channel", mode="hybrid"))
    assert bodies(hybrid) == ["Reports go to the ops channel."] and endpoint.calls == []
    keyword = s.search(HUMAN, SearchQuery(query="deploy window", mode="keyword"))
    assert bodies(keyword) == ["The deploy window is Friday afternoon."]
    with pytest.raises(SemanticUnavailable) as raised:
        s.search(HUMAN, SearchQuery(query="ops", mode="semantic"))
    assert "Semantic search is not available" in str(raised.value) and embeddings.PAID_CLOSED_REASON in str(raised.value)
    assert s.backfill() in ({"embedded": 0, "more": False, "model": None}, {"embedded": 0, "more": False}) or s.backfill().get("embedded") == 0
    assert endpoint.calls == []                                                                 # 어느 길로도 HTTP 는 0 이다
    status = s.status()["embeddings"]
    assert status["enabled"] is False and status["paused"] is True and status["reason"] == embeddings.PAID_CLOSED_REASON
    assert KEY not in json.dumps(s.status())


def test_the_same_setup_with_the_switch_off_does_call_the_endpoint(vectors, clock, monkeypatch, endpoint):
    """(양성 대조) 닫힘을 풀면 같은 쓰기 · 검색이 임베딩 요청을 보낸다 - 위 시험의 0 이 감시기가 죽어서가 아니라 닫힘 때문이라는 증거다."""
    choose(monkeypatch)
    monkeypatch.setattr(embeddings, "CLOSE_PAID_PROVIDERS", False)
    s = store(clock)
    memory_settings.save({"prices": {embeddings.fingerprint(s.selection()): {
        "input_usd_per_mtok": 0.02, "source_url": "https://example.test/pricing", "checked_at": clock().isoformat(),
        "expires_at": (clock() + timedelta(days=365)).isoformat()}}})        # 문이 열려도 가격을 모르면 부르지 않는다(D544)
    write(s, "Reports go to the ops channel.")
    s.search(HUMAN, SearchQuery(query="ops channel", mode="hybrid"))
    assert len(endpoint.calls) >= 1


def test_a_local_provider_is_called_as_before(vectors, clock, monkeypatch, endpoint):
    choose(monkeypatch, base="http://127.0.0.1:1234/v1", key=None)
    s = store(clock)
    write(s, "Reports go to the ops channel.")
    assert len(endpoint.calls) == 1 and endpoint.calls[0]["input"] == ["Reports go to the ops channel."]


# ═══ 기동 backfill ══════════════════════════════════════════════════════════
@pytest.mark.parametrize("base", [None, PAID_URL])
def test_the_startup_backfill_does_not_start_for_a_closed_provider_and_does_for_a_local_one(tmp_path, monkeypatch, base):
    """lifespan 이 `opted_in()` 일 때만 backfill 작업을 띄운다 - 닫힌 제공자에서는 작업이 아예 뜨지 않는다."""
    from starlette.testclient import TestClient

    from backend import storage
    from backend.main import create_app
    from backend.memory import backfill as memory_backfill

    started: list[str] = []

    async def recorder(*args, **kwargs):
        started.append("started")

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(memory_backfill, "run_forever", recorder)
    local = {"base_url": "http://localhost:8100", "client": ("127.0.0.1", 50000)}
    choose(monkeypatch, base=base)
    assert embeddings.selection().closed is True
    with TestClient(create_app(), **local):
        pass
    assert started == []
    choose(monkeypatch, base="http://127.0.0.1:1234/v1", key=None)
    with TestClient(create_app(), **local):
        pass
    assert started == ["started"]
    assert storage.root() == tmp_path


# ═══ 설정 화면의 상태 ════════════════════════════════════════════════════════
@pytest.mark.parametrize("base", [None, PAID_URL])
def test_the_settings_status_names_the_pause_and_keeps_the_chosen_provider(tmp_path, monkeypatch, base):
    from starlette.testclient import TestClient

    from backend.main import create_app
    from conftest import TEST_API_TOKEN

    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    choose(monkeypatch, base=base)
    client = TestClient(create_app(), base_url="http://localhost:8100", client=("127.0.0.1", 50000), headers={"Authorization": f"Bearer {TEST_API_TOKEN}"})
    got = client.get("/api/settings/memory-embeddings")
    assert got.status_code == 200
    status = got.json()["status"]
    assert status["enabled"] is False and status["paused"] is True and status["provider"] == "openai" and status["reason"] == embeddings.PAID_CLOSED_REASON
    assert KEY not in got.text
