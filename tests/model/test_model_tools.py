"""로컬 모델을 도구로 쓰기 - 고르기 · 저장 · 부르기 · 판이 바뀐 Labs 모델 · 거절의 문장(실 네트워크 0)."""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from backend import local_models, model_tools, skill_store, spend_gate, studio_tools

from _local_servers import OLLAMA, install, labs_doc


@pytest.fixture
def servers(monkeypatch, tmp_path):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    return install(monkeypatch)


def sorter(**changes: Any) -> studio_tools.ToolCreate:
    return studio_tools.ToolCreate(**{"id": "ticket_sorter", "name": "Ticket sorter", "description": "Sorts a message into one code.",
                                      "operation": "model", "model": "ollama:local-writer:4b", "expression": "Answer with one code.", **changes})


def ask(text: str = "I was charged twice", ident: str = "ticket_sorter") -> str:
    return studio_tools.call(ident, studio_tools.ToolCall(arguments={"input": text}))["output"]


def test_a_saved_model_answers_with_its_instructions_and_the_given_text(servers):
    saved = studio_tools.save("ticket_sorter", sorter())
    assert (saved["operation"], saved["parameters"], saved["model"]) == ("model", ["input"], "ollama:local-writer:4b")
    assert ask() == "BILLING"
    [(url, body)] = servers.asked
    assert url == f"{OLLAMA}/v1/chat/completions" and body["model"] == "local-writer:4b"
    assert body["messages"] == [{"role": "system", "content": "Answer with one code."}, {"role": "user", "content": "I was charged twice"}]
    assert body["reasoning_effort"] == "none" and body["temperature"] == 0


def test_no_instructions_sends_only_the_text(servers):
    studio_tools.save("ticket_sorter", sorter(expression=""))
    ask("hello")
    assert servers.asked[0][1]["messages"] == [{"role": "user", "content": "hello"}]


def test_a_draft_runs_without_being_saved(servers):
    draft = studio_tools.ToolTry(operation="model", model="ollama:local-writer:4b", expression="One code.", arguments={"input": "hi"})
    assert studio_tools.attempt(draft) == {"output": "BILLING"}
    assert studio_tools.listing()["tools"] == []


@pytest.mark.parametrize("change", [{"model": None}, {"model": "remote:gpt"}, {"model": "ollama:"}, {"model": "ollama:a\nb"}, {"serverId": "x"},
                                    {"operation": "template"}])
def test_a_model_tool_names_one_model_on_this_computer(change):
    with pytest.raises(ValueError):
        sorter(**change)


def test_a_labs_model_stays_the_same_tool_when_its_revision_rises(servers):
    servers.labs = [labs_doc(revision=7)]
    ref = f"labs:{servers.labs[0]['endpoint_id']}"
    studio_tools.save("ticket_sorter", sorter(model=ref))
    ask()
    servers.labs = [labs_doc(revision=8)]
    ask()
    assert [url.split("/serve/")[1] for url, _ in servers.asked] == [f"{ref[5:]}@r{n}/v1/chat/completions" for n in (7, 8)]
    assert [body["model"].rsplit("@", 1)[1] for _, body in servers.asked] == ["r7", "r8"]


@pytest.mark.parametrize("given,kept", [("ollama:local-writer:4b", "ollama:local-writer:4b"), ("ollama:notes", "ollama:notes:latest")])
def test_a_model_is_kept_under_the_name_its_server_uses(servers, given, kept):
    servers.ollama = [{"name": "local-writer:4b"}, {"name": "notes:latest"}]
    assert studio_tools.save("ticket_sorter", sorter(model=given))["model"] == kept


def test_the_chat_name_of_a_labs_model_works_and_loses_its_revision(servers):
    servers.labs = [labs_doc(revision=7)]
    ident = servers.labs[0]["endpoint_id"]
    assert studio_tools.save("ticket_sorter", sorter(model=f"labs:{ident}@r3"))["model"] == f"labs:{ident}"


def test_other_weights_under_the_same_labs_model_need_a_person_to_choose_again(servers):
    servers.labs = [labs_doc()]
    saved = studio_tools.save("ticket_sorter", sorter(model=f"labs:{servers.labs[0]['endpoint_id']}"))
    path = studio_tools._path("ticket_sorter")
    row = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**row, "weightsDigest": "sha256:" + "0" * 64}), encoding="utf-8")
    with pytest.raises(skill_store.SkillError, match="replaced in Labs"):
        ask()
    assert not servers.asked
    # 다시 저장하는 것이 다시 고르는 것이다
    version = studio_tools.read("ticket_sorter")["version"]
    fields = sorter(model=saved["model"]).model_dump(exclude={"id"})
    studio_tools.save("ticket_sorter", studio_tools.ToolUpdate(**fields, baseVersion=version))
    assert ask() == "BILLING"


def test_renaming_a_tool_does_not_need_its_model_server(servers):
    saved = studio_tools.save("ticket_sorter", sorter())
    servers.ollama = None
    fields = sorter(name="Sorter").model_dump(exclude={"id"})
    changed = studio_tools.save("ticket_sorter", studio_tools.ToolUpdate(**fields, baseVersion=saved["version"]))
    assert changed["name"] == "Sorter"
    with pytest.raises(skill_store.SkillError, match="Ollama isn't running"):
        studio_tools.save("other", sorter(id="other"))


@pytest.mark.parametrize("change,message", [
    ({"ollama": None}, "Ollama isn't running. Start it and try again."),
    ({"ollama": []}, "This model is no longer in Ollama. Choose another one."),
    ({"ollama": [{"name": "local-writer:4b", "remote_host": "https://example.com"}]}, "runs on Ollama's servers"),
    ({"shows": {"local-writer:4b": {"capabilities": ["embedding"]}}}, "doesn't answer in text"),
    ({"status": 429}, "busy"),
    ({"status": 400, "answer": {"error": {"message": "the request exceeds the\navailable context size"}}},
     "Ollama could not run this model: the request exceeds the available context size"),
    ({"status": 500, "answer": {}}, "Ollama could not run this model."),
    ({"answer": {"choices": []}}, "can't read"),
    ({"answer": {"choices": [{"message": {"content": None}}]}}, "gave no answer"),
    ({"answer": httpx.ReadTimeout("slow")}, "took too long"),
    ({"answer": httpx.ReadError("gone")}, "Ollama stopped answering"),
])
def test_a_model_that_cannot_answer_says_why(servers, change, message):
    studio_tools.save("ticket_sorter", sorter())
    for name, value in change.items():
        setattr(servers, name, value)
    with pytest.raises(skill_store.SkillError) as refused:
        ask()
    assert message in str(refused.value)


def test_thoughts_are_left_out_and_a_cut_answer_says_so(servers):
    studio_tools.save("ticket_sorter", sorter())
    servers.answer = {"choices": [{"message": {"content": "<think>\nIs it billing?\n</think>\n\nBILLING"}, "finish_reason": "length"}]}
    assert ask() == "BILLING\n\n[The answer was cut off at the length limit.]"


def test_too_many_calls_at_once_are_told_to_wait(servers):
    studio_tools.save("ticket_sorter", sorter())
    taken = [model_tools._slots.acquire(blocking=False) for _ in range(model_tools.MAX_CALLS)]
    try:
        with pytest.raises(skill_store.SkillError, match="busy"):
            ask()
    finally:
        for _ in taken:
            model_tools._slots.release()
    assert ask() == "BILLING"


def test_members_do_not_read_which_model_a_shared_tool_uses(servers):
    saved = studio_tools.save("ticket_sorter", sorter())
    studio_tools.publish("ticket_sorter", saved["version"], True)
    assert studio_tools.read("ticket_sorter", public_only=True)["model"] is None
    assert studio_tools.read("ticket_sorter")["model"] == "ollama:local-writer:4b"


def test_the_cost_door_keeps_the_call_on_this_computer(servers, monkeypatch):
    row = spend_gate.ENTRANCES["tool.local_model"]
    assert row.door == "source_closed" and spend_gate._installed(row, None)
    studio_tools.save("ticket_sorter", sorter())
    found = local_models.find_model("ollama:local-writer:4b")
    monkeypatch.setattr(local_models, "find_model", lambda ref, **kw: {**found, "base_url": "https://api.example.com/v1"})
    with pytest.raises(skill_store.SkillError, match="isn't on this computer"):
        ask()
    monkeypatch.setattr(local_models, "find_model", lambda ref, **kw: found)
    monkeypatch.setattr(model_tools, "COST_DOOR", False)
    with pytest.raises(skill_store.SkillError, match="isn't on this computer"):
        ask()
    assert not servers.asked
