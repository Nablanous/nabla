"""Nabla Labs 가 판을 올려도 팀 실행 · 가용성 · Chat 이 같은 모델을 찾는다 - endpoint 와 가중치가 같을 때만(D768, 실 네트워크 0)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from backend import availability, chat_local_agents, local_models, model_refresh
from backend.executor.adapters.openai_compat import OpenAICompatAdapter

from _local_servers import LABS, install, labs_doc

OTHER_WEIGHTS = "sha256:" + "9" * 64
REPLACED = "This model was replaced in Labs. Choose it again."
GONE = "This model isn't turned on in Labs. Turn it on there, or choose another one."


@pytest.fixture
def servers(monkeypatch):
    monkeypatch.setattr(availability, "_probe_port", lambda _url: True)
    fake = install(monkeypatch)
    fake.labs = [labs_doc(3)]
    return fake


def row(**api) -> dict:
    """3판일 때 만든 에이전트의 모델 행."""
    made = chat_local_agents.model_row(local_models.find_model("labs:" + labs_doc(3)["endpoint_id"]), "helper")
    return {**made, "api": {k: v for k, v in {**made["api"], **api}.items() if v is not None}}


def call(entry: dict, *, model: str | None = None, on_progress=None) -> tuple[object, list[tuple[str, dict]]]:
    asked: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        asked.append((str(request.url), body))
        if body.get("stream"):
            return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"BILLING"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={"choices": [{"message": {"content": "BILLING"}, "finish_reason": "stop"}]})

    adapter = OpenAICompatAdapter(entry, transport=httpx.MockTransport(handler))
    result = asyncio.run(adapter.call("Which team?", {"id": "n1", "model": {"id": entry["id"], **({"submodel": model} if model else {})}}, Path("."),
                                      on_progress=on_progress))
    assert adapter.base_url == entry["api"]["base_url"]          # 여러 노드가 함께 쓰는 어댑터다 - 자기 칸은 그대로다
    return result, asked


# ── 팀 실행 ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("on_progress", [None, lambda _event: None], ids=["json", "stream"])
def test_a_team_run_calls_the_revision_labs_serves_now(servers, on_progress):
    entry, now = row(), labs_doc(5)
    servers.labs = [now]
    result, asked = call(entry, on_progress=on_progress)
    assert (result.ok, result.text) == (True, "BILLING")
    assert [(url, body["model"]) for url, body in asked] == [(f"{now['base_url']}/chat/completions", now["model_name"])]


def test_a_name_saved_on_the_node_follows_too_but_no_other_name_does(servers):
    entry, now = row(), labs_doc(5)
    servers.labs = [now]
    assert call(entry, model=labs_doc(2)["model_name"])[1][0][1]["model"] == now["model_name"]
    assert call(entry, model="someone-else")[1][0][1]["model"] == "someone-else"          # 모르는 이름을 이 모델로 바꾸지 않는다 - Labs 가 거절한다


@pytest.mark.parametrize("change,said", [
    (lambda fake: setattr(fake, "labs", [labs_doc(4, weights=OTHER_WEIGHTS)]), REPLACED),
    (lambda fake: setattr(fake, "labs", []), GONE),
    (lambda fake: setattr(fake, "labs", None), GONE),
], ids=["other weights", "gone", "labs is off"])
def test_a_model_that_is_not_the_chosen_one_is_never_called(servers, change, said):
    entry = row()
    change(servers)
    result, asked = call(entry)
    assert (result.ok, result.error, asked) == (False, said, [])


def test_another_endpoint_under_the_same_name_is_never_used_instead(servers):
    entry, twin = row(), labs_doc(3)
    twin.update(endpoint_id="ep_" + "0" * 16, base_url=f"{LABS}/serve/ep_{'0' * 16}@r3/v1")
    servers.labs = [twin]
    assert call(entry)[0].error == GONE


def test_a_row_without_its_weights_stays_on_the_revision_it_was_saved_with(servers):
    """손으로 이은 행에는 견줄 가중치가 없다 - 새 판이 같은 모델인지 모르므로 따라가지 않는다."""
    entry = row(weights_digest=None)
    servers.labs = [labs_doc(5)]
    assert [url for url, _ in call(entry)[1]] == [f"{labs_doc(3)['base_url']}/chat/completions"]
    assert availability._check_api(entry) == (False, GONE)


# ── 가용성 · 새로 고침 ─────────────────────────────────────────────────────────
def test_the_agent_stays_available_across_revisions_and_says_why_when_it_is_not(servers):
    entry = row()
    servers.labs = [labs_doc(5)]
    assert availability._check_api(entry) == (True, "Local API available")
    servers.labs = [labs_doc(4, weights=OTHER_WEIGHTS)]
    assert availability._check_api(entry) == (False, REPLACED)
    servers.labs = [labs_doc(5, role="embedding", embedding=True)]
    assert availability._check_api(entry) == (False, f"Model '{entry['api']['model']}' is a embedding model, not an agent model")


def test_a_model_that_follows_its_revision_has_no_list_to_read_again(servers):
    assert model_refresh.source_for(row()) is None
    assert model_refresh.source_for(row(weights_digest=None)) == model_refresh.SOURCE_LOCAL_API
