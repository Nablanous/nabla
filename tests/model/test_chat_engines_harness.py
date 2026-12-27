"""엔진에 드라이버가 없어 Nabla 가 띄우는 명령까지 주는 하네스(DeepSeek, D880)가 Chat 에 서는 길 - 엔진의 목록(계약 4.8), Agent Hub 의 줄, 거절의 말, 비용 기록.

세계는 채팅 엔진 시험의 세계에 저장소의 진짜 `dsh` 행 둘을 더한 것이다. 설치본은 임시 폴더의 가짜 npm 패키지이고 키는 지어낸 글이다. 엔진 · dsh · Node 는 뜨지
않는다.
"""
from __future__ import annotations

import json

import pytest

from _agent_specs import base_doc
from _chat_engine_world import engine_connection, world
from _fake_harness import install, on_path
from _paths import REPO_ROOT
from backend import (agent_readiness, agent_status, audit, availability, chat_engine, chat_engines, engine_threads, harness_acp, harness_catalog, roster,
                     spend_chat_engine, storage)
from backend.chat_engine import EngineError
from backend.executor.adapters.acp_cli import AcpCLIAdapter

REAL_AUTH, REAL_INSTALLATION = agent_status.auth_status, agent_status.installation      # 세계가 봉인하기 전의 제품 함수
KEY = "sk-test-NOT-A-REAL-KEY-" + "71aa"
IID = "hub-deepseek"
TEAMS = "DeepSeek works in Chat. Teams and routines can't use it yet."


def _repo_row(file: str, key: str | None, hid: str) -> dict:
    doc = json.loads((REPO_ROOT / "registry" / file).read_text(encoding="utf-8"))
    return next(row for row in (doc[key] if key else doc) if row["id"] == hid)


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """DeepSeek 이 깔리고 키가 있고 켜진 PC. 시험은 여기서 하나씩 뺀다."""
    root = world(tmp_path, monkeypatch)
    monkeypatch.setattr(engine_threads, "_call", _down)
    models = storage.registry_dir() / "models.json"
    models.write_text(json.dumps([*json.loads(models.read_text(encoding="utf-8")), _repo_row("models.json", None, "dsh-acp")]), encoding="utf-8")
    table = storage.registry_dir() / harness_catalog.CATALOG_FILE
    rows = json.loads(table.read_text(encoding="utf-8"))["harnesses"]
    table.write_text(json.dumps({"harnesses": [*rows, _repo_row("harnesses.json", "harnesses", "dsh")]}), encoding="utf-8")
    command = install(tmp_path / "npm")
    on_path(monkeypatch, dsh=command, node=str(tmp_path / "node"))
    monkeypatch.setattr(harness_acp, "engine_node", lambda: None)
    monkeypatch.setattr(harness_acp, "_node_version", lambda node, environ=None: (26, 13, 1))
    monkeypatch.setattr(agent_status, "installation", lambda doc, **kwargs: REAL_INSTALLATION(doc, **kwargs) if doc["id"] == "deepseek" else (True, None))
    monkeypatch.setattr(agent_status, "auth_status", lambda doc, *args, **kwargs: REAL_AUTH(doc, *args, **kwargs) if doc["id"] == "deepseek"
                        else agent_status.AuthEvidence(agent_status.AuthStatus("unknown", "none")))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    save_key(root)
    roster.save_agent(base_doc("deepseek", "dsh-acp", name="DeepSeek"))
    return root


def _down(method, path, **kwargs):
    raise EngineError(503, "engine_unreachable", engine_threads.ENGINE_DOWN)


def save_key(root, value=KEY):
    (root / ".env").write_text(f"DEEPSEEK_API_KEY={value}\n" if value else "", encoding="utf-8")


def engine(monkeypatch, *, harnesses: bool, instances=()):
    """그 엔진이 답하는 목록(계약 6c) - `harnesses` 가 거짓이면 D880 앞의 엔진이다."""
    doc = {"drivers": [{"driver": d, "displayName": d, "defaultInstanceId": None if d == "acpRegistry" else d, "secondAccounts": False,
                        **({"harnesses": True} if harnesses and d == "acpRegistry" else {})} for d in (*chat_engines.DEFAULT_DRIVERS, "acpRegistry")],
           "instances": list(instances), "keepAwake": True, "runningKnown": True, "appliedRevision": "r1"}
    monkeypatch.setattr(engine_threads, "_call", lambda method, path, **kwargs: doc)
    chat_engines.read_engine()
    return doc


def row():
    return next((r for r in chat_engines.control_listing()["engines"] if r["instanceId"] == IID), None)


def refusal():
    return next(a for a in chat_engine.listing()["installed"] if a["agentId"] == "deepseek")["refusal"]


# ── 엔진의 목록 ─────────────────────────────────────────────────────────────
def test_the_engine_gets_one_row_with_the_command_and_never_the_key(pc, monkeypatch):
    engine(monkeypatch, harnesses=True)
    got = row()
    assert got == {"instanceId": IID, "driver": "acpRegistry", "displayName": "DeepSeek", "homePath": None, "enabled": True, "account": "harness",
                   "harness": "dsh", "launch": harness_acp.launch(harness_acp.HARNESSES["dsh"])}
    listing = chat_engines.control_listing()
    assert KEY not in json.dumps(listing) and listing["revision"] == chat_engines.control_listing()["revision"]
    assert refusal() is None


def test_an_engine_that_does_not_know_the_row_never_sees_it(pc, monkeypatch):
    """모르는 줄이 하나라도 있으면 옛 엔진은 목록 전체를 버린다 - 다른 에이전트까지 Chat 에서 사라지지 않게 싣지 않고, 사람에게는 까닭을 말한다."""
    assert row() is None                                                    # 엔진을 아직 읽지 못했다 - 받는지 모르면 싣지 않는다
    assert refusal() == {"code": "engine_starting", "message": "Chat is still starting."}
    assert chat_engines.owner_listing()["agents"]["deepseek"]["refusal"]["code"] == "engine_starting"
    engine(monkeypatch, harnesses=False)
    assert row() is None
    assert refusal() == {"code": "engine_outdated", "message": "Restart or update Nabla to use this agent in Chat."}
    owner = chat_engines.owner_listing()["agents"]["deepseek"]
    assert (owner["instanceId"], owner["refusal"]["code"]) == (None, "engine_outdated")
    engine(monkeypatch, harnesses=True)
    assert row() is not None
    monkeypatch.setattr(engine_threads, "_call", _down)                      # 엔진이 잠깐 닿지 않아도 마지막에 들은 답을 쓴다
    assert row() is not None
    saved = json.loads(chat_engines._store_path().read_text(encoding="utf-8"))
    del saved["known"]["harnesses"]                                          # 이 칸이 없던 판에서 업데이트했다 - 새 엔진이 답할 때까지는 모른다
    chat_engines._store_path().write_text(json.dumps(saved), encoding="utf-8")
    assert row() is None and refusal()["code"] == "engine_starting"


def test_two_registrations_of_one_harness_share_its_one_row(pc, monkeypatch):
    engine(monkeypatch, harnesses=True)
    roster.save_agent(base_doc("deepseek-two", "dsh-acp", name="DeepSeek two"))
    mine = [r for r in chat_engines.control_listing()["engines"] if r["account"] == "harness"]
    assert len(mine) == 1
    agents = chat_engines.owner_listing()["agents"]
    assert agents["deepseek"]["instanceId"] == agents["deepseek-two"]["instanceId"] == mine[0]["instanceId"]


def test_the_switch_and_the_name_work_like_any_other_agent(pc, monkeypatch):
    engine(monkeypatch, harnesses=True)
    before = chat_engines.control_listing()["revision"]
    owner = chat_engines.set_switch(IID, {"enabled": False})
    assert row()["enabled"] is False and chat_engines.control_listing()["revision"] != before
    mine = next(e for e in owner["engines"] if e["instanceId"] == IID)
    assert (mine["name"], mine["account"], mine["useInChat"]) == ("DeepSeek", "harness", False)
    assert refusal()["code"] == "disabled"
    chat_engines.set_switch(IID, {"enabled": True})
    assert row()["enabled"] is True
    assert chat_engines.display_name(IID) == "DeepSeek"
    roster.save_agent({**roster.get_agent("deepseek"), "enabled": False})
    assert row()["enabled"] is False


# ── 아직 쓸 수 없을 때 ──────────────────────────────────────────────────────
def test_a_saved_key_is_what_turns_it_on(pc, monkeypatch):
    engine(monkeypatch, harnesses=True)
    save_key(pc, None)
    assert row()["enabled"] is False
    assert refusal() == {"code": "key_missing", "message": "Add your DeepSeek API key before using it in Chat."}
    status = agent_status.snapshot(roster.get_agent("deepseek"), purpose="screen")
    assert (status.auth.source, status.auth.status, status.unavailable_reason) == ("harness_key", "unauthenticated", "key_missing")
    save_key(pc)
    assert row()["enabled"] is True and refusal() is None
    status = agent_status.snapshot(roster.get_agent("deepseek"), purpose="screen")
    assert (status.auth.source, status.auth.status) == ("harness_key", "authenticated")


def test_the_harness_own_sign_in_is_enough_to_try(pc, monkeypatch):
    engine(monkeypatch, harnesses=True)
    save_key(pc, None)
    monkeypatch.setattr(harness_acp, "own_credentials", lambda harness: True)
    assert row()["enabled"] is True and refusal() is None
    assert agent_status.snapshot(roster.get_agent("deepseek"), purpose="screen").auth.status == "unknown"


def test_a_computer_without_a_usable_node_hears_it_before_the_first_message(pc, monkeypatch):
    engine(monkeypatch, harnesses=True)
    monkeypatch.setattr(harness_acp, "_node_version", lambda node, environ=None: (22, 20, 0))
    assert row()["enabled"] is False
    assert refusal() == {"code": "cannot_start", "message": "DeepSeek needs Node.js 24.22.3 or 26.13.1 or later. This computer has 22.20.0. Get it from nodejs.org."}


def test_only_the_official_package_counts_as_installed(pc, tmp_path, monkeypatch):
    engine(monkeypatch, harnesses=True)
    assert harness_catalog.installed_path("dsh") is not None
    on_path(monkeypatch, dsh=install(tmp_path / "other", package="another-dsh"), node="node")
    assert harness_catalog.installed_path("dsh") is None
    assert row()["enabled"] is False and refusal()["code"] == "not_installed"


def test_the_saved_key_is_shown_as_saved_and_not_as_verified(pc):
    doc = roster.get_agent("deepseek")
    status = {"installed": True, "logged_in": True, "snapshot": {"auth": {"status": "authenticated", "source": "harness_key"}}}
    said = agent_readiness.readiness(doc, status)
    assert said["reason"] == "Its API key is saved, not verified yet. It turns green after its first successful chat turn."
    status = {"installed": True, "logged_in": False, "snapshot": {"auth": {"status": "unauthenticated", "source": "harness_key"}}}
    said = agent_readiness.readiness(doc, status)
    assert (said["reason"], said["source"]) == ("API key missing. Add it in Agent Hub › Providers.", "key")


# ── 아직 닫혀 있는 길 ───────────────────────────────────────────────────────
def test_nabla_never_starts_a_thread_with_it_because_the_engine_could_pick_another_agent(pc, monkeypatch):
    engine(monkeypatch, harnesses=True)
    got = chat_engine.basic_target(roster.get_agent("deepseek"))
    assert got["target"] is None and got["refusal"] == {"code": "unsupported_base", "message": chat_engines.CHAT_ONLY_WHY}
    assert engine_threads.target_for("deepseek") == (None, got["refusal"])


async def test_teams_are_stopped_in_the_check_and_again_in_the_adapter(pc, tmp_path):
    """팀의 권한 다이얼을 이 하네스로 재기 전에는 돌리지 않는다 - 목록의 판정을 비켜 가도 어댑터가 프로세스를 띄우기 전에 멈춘다."""
    entry = _repo_row("models.json", None, "dsh-acp")
    assert availability._cli_declaration_block(entry) == TEAMS
    assert harness_catalog.works_in_table()["dsh"] == harness_catalog.CHAT_ONLY
    for command in ("dsh", r"C:\tools\dsh.cmd"):
        edited = {**entry, "command": command, "acp": {**entry["acp"], "permission_levels": {"full": "enforced", "edits": "enforced", "plan": "enforced"}}}
        result = await AcpCLIAdapter(edited).call("QUESTION", {"id": "n"}, tmp_path, timeout=5.0)
        assert not result.ok and result.error == TEAMS


# ── 비용 기록 ───────────────────────────────────────────────────────────────
def turn(**changes) -> dict:
    return {"phase": "turn.start", "threadId": "t-1", "runId": "r-1", "attemptId": "a-1", "instanceId": IID, "driver": "acpRegistry", "agentId": None,
            "model": "deepseek-v4-pro", "homePath": None, "envNames": [], "transport": "cli", "runtimeMode": "approval-required", "threadCreatedBy": "user",
            "threadCreationSource": "web", "messageCreatedBy": "user", "messageCreationSource": "web", "subagent": False, "parentThreadId": None, **changes}


@pytest.mark.parametrize(("changes", "billing", "meter"), [
    ({}, "metered", "harness_key"),
    ({"instanceId": "hub-gone"}, "metered", "harness_key"),                    # 로스터에서 지운 편 - 어느 하네스였는지 모르면 구독이라 부르지 않는다
    ({"instanceId": "kimi_acp"}, "subscription", None),                         # 사람이 엔진에 스스로 더한 ACP 에이전트
    ({"instanceId": "claudeAgent", "driver": "claudeAgent", "model": "claude-sonnet-5-5"}, "subscription", None),
])
def test_a_turn_on_the_persons_key_is_recorded_as_metered_and_decided_the_same(pc, monkeypatch, changes, billing, meter):
    engine(monkeypatch, harnesses=True)
    engine_connection()
    written = []
    monkeypatch.setattr(audit, "record", lambda kind, summary, **fields: written.append((kind, fields["detail"])))
    answer = spend_chat_engine.admit({"id": chat_engine.CONNECTION_ID}, turn(**changes))
    assert (answer["decision"], answer["billingClass"]) == ("allow", "subscription")       # 판정과 엔진에 주는 답(계약 4.3)은 그대로다
    [(kind, detail)] = written
    assert (kind, detail["billingClass"], detail.get("meteredBy")) == (chat_engine.ENGINE_ADMISSION, billing, meter)


def test_the_label_never_changes_a_decision(pc, monkeypatch):
    """종량이라는 표지는 감사 줄의 것이다 - 같은 턴을 판정에 물으면 하네스인지와 상관없이 같은 답이다."""
    engine(monkeypatch, harnesses=True)
    req = spend_chat_engine.admission_request(turn())
    other = spend_chat_engine.admission_request(turn(instanceId="kimi_acp"))
    assert spend_chat_engine.key_metered(req) is True and spend_chat_engine.key_metered(other) is False
    strip = lambda got: {**got, "ticket": bool(got["ticket"])}                               # noqa: E731
    assert strip(spend_chat_engine.decide(req)) == strip(spend_chat_engine.decide(other))


#: 사람이 시작하지 않은 차례 - 판정표(`persons_turn`)의 낱말이다
BY_AN_AGENT = [{"threadCreatedBy": "agent", "threadCreationSource": "mcp"}, {"messageCreatedBy": "agent", "messageCreationSource": "mcp"}, {"subagent": True},
               {"delegatedFromThreadId": "t-0"}, {"lineage": {"launchedByThreadId": "t-0", "ancestors": ["t-0"], "rootThreadId": "t-0", "truncated": False}},
               {"threadCreatedBy": None, "threadCreationSource": None}]


@pytest.mark.parametrize("changes", BY_AN_AGENT)
def test_only_a_person_starts_a_turn_on_the_persons_key(pc, monkeypatch, changes):
    """다른 에이전트가 맡기거나 말을 넣은 차례는 사람의 DeepSeek 키를 쓰지 못한다 - 사람이 스스로 더한 ACP 에이전트의 판정은 그대로다."""
    engine(monkeypatch, harnesses=True)
    got = spend_chat_engine.decide(spend_chat_engine.admission_request(turn(**changes)))
    assert (got["decision"], got["ticket"]) == ("refuse", None)
    assert got["reason"] == {"code": "not_delegatable", "message": "Only a person can start DeepSeek.", "hint": "Other agents can't use it yet."}
    other = spend_chat_engine.decide(spend_chat_engine.admission_request(turn(instanceId="kimi_acp", **changes)))
    assert other["decision"] == "allow"


def test_a_harness_nabla_no_longer_knows_is_refused_to_agents_too(pc, monkeypatch):
    engine(monkeypatch, harnesses=True)
    got = spend_chat_engine.decide(spend_chat_engine.admission_request(turn(instanceId="hub-gone", subagent=True)))
    assert got["reason"]["message"] == "Only a person can start this agent."
