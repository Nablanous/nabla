"""에이전트 목록은 요청 하나에 한 번만 짓고, 지을 때 에이전트마다 저장소 잠금을 잡지 않는다. 엔진과 에이전트의 도구가 이 목록을 늘 부른다."""
from datetime import datetime, timezone

import pytest

from _chat_engine_world import custom, world
from backend import atomic_io, chat_engine, repository_edit, setup_requests, storage, studio_tools
from backend.automations import authoring

NOW = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(authoring, "clock", lambda: NOW)
    return world(tmp_path, monkeypatch)


def counted(monkeypatch, module, name):
    real, calls = getattr(module, name), []

    def call(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, call)
    return calls


def switched_on(ident, **fields):
    doc = custom(ident, **fields)
    chat_engine.write_setting(doc["id"], enabled=True)
    return doc["id"]


def waiting(ident, agent):
    return setup_requests.ask_create(
        {"id": ident, "name": ident.title(), "agentId": agent, "task": "Review changes", "runsIn": "chat", "permission": "ask",
         "everyMinutes": 90, "timezone": "UTC"},
        origin={"kind": "agent", "source": "chat_engine", "agent_id": "codex", "thread_id": f"thread-{ident}"}, by="codex", turn_on=True)


def test_waiting_requests_share_one_agent_list(monkeypatch):
    agent = switched_on("reviewer")
    asked = {waiting(ident, agent) for ident in ("morning", "noon", "evening")}
    alone = {ident: {k: v for k, v in setup_requests.get(ident).items() if k not in ("choices", "asked_mark")} for ident in asked}
    built = counted(monkeypatch, chat_engine, "_all_agents")
    rows = setup_requests.list_requests()
    assert len(built) == 1
    assert {row["id"]: row for row in rows} == alone and all(row["problem"] is None for row in rows)
    built.clear()
    assert setup_requests.get(next(iter(asked)))["problem"] is None and len(built) == 1


def test_more_agents_do_not_take_the_repository_lock_more_often(monkeypatch):
    switched_on("first")
    chat_engine.engine_agents()
    taken = counted(monkeypatch, repository_edit, "transaction")
    chat_engine.engine_agents()
    with_one = len(taken)
    for ident in ("second", "third", "fourth"):
        switched_on(ident)
    taken.clear()
    assert sum(item.refusal is None for item in chat_engine.engine_agents()) == 4
    assert len(taken) == with_one


def test_each_agent_still_reads_its_own_tools_and_its_newest_soul():
    for ident in ("first", "second"):
        switched_on(ident, soul=f"You are {ident}.")
    folder = studio_tools._folder()
    folder.mkdir(parents=True, exist_ok=True)
    atomic_io.write_json(folder / "gauge.json", {
        "id": "gauge", "name": "Gauge", "description": "Reads the gauge", "icon": "tag", "operation": "template", "expression": "{{value}}",
        "serverId": None, "toolName": None, "published": False, "attachedAgentIds": ["second"], "provenance": {}})
    texts = {item.agent_id: item.instructions for item in chat_engine.engine_agents()}
    assert "gauge: Reads the gauge" in texts["second"] and "gauge" not in texts["first"]
    secret = "sk-" + "Q7x" * 12
    (storage.registry_dir() / "souls" / "first.md").write_text(f"You changed. Use {secret}.\n", encoding="utf-8")
    text = chat_engine.find("first").instructions
    assert "You changed." in text and secret not in text and chat_engine.REDACTED in text
