"""Chat 에 쓸 엔진의 목록(D672, 포크 계약 4.8 · 6c · 8a) - `backend/chat_engines.py` 의 판정.

세계는 채팅 엔진 시험의 세계(`_chat_engine_world.world` - 기반 등록 `claude` · `claude-work` · `codex` · `agy`)다. 엔진의 목록(`GET /api/nabla/engines`)은
`engine_threads._call` 을 갈아 끼워 준다 - 실제 엔진 · CLI 는 뜨지 않는다. 계정 폴더는 데이터 뿌리 밖의 임시 폴더다.
"""
from __future__ import annotations

import json
import os

import pytest

from backend import agent_readiness, agent_status, chat_engine, chat_engines, ended_sign_ins, engine_threads, roster, storage
from backend.chat_engine import EngineError

from _agent_specs import base_doc
from _chat_engine_world import account, custom, world


@pytest.fixture
def root(tmp_path, monkeypatch):
    out = world(tmp_path, monkeypatch)
    monkeypatch.setattr(engine_threads, "_call", _down)
    return out


def _down(method, path, **kwargs):
    raise EngineError(503, "engine_unreachable", engine_threads.ENGINE_DOWN)


def listing(*, instances=(), drivers=None, running_known=True, keep_awake=True):
    """엔진이 내는 꼴의 목록 하나(계약 6c)."""
    names = drivers if drivers is not None else [*chat_engines.DEFAULT_DRIVERS, "acpRegistry"]
    return {"drivers": [{"driver": d, "displayName": chat_engines.DRIVER_NAMES.get(d, d), "defaultInstanceId": None if d == "acpRegistry" else d,
                         "secondAccounts": d in chat_engines.SECOND_DRIVERS} for d in names],
            "instances": [dict({"instanceId": "codex", "driver": "codex", "kind": "default", "displayName": None, "enabled": True, "installed": True,
                                "version": "0.170.0", "status": "ready", "message": None, "auth": "authenticated", "authLabel": "ChatGPT Plus",
                                "signInInChat": False, "running": False, "listed": True, "pendingEnabled": None}, **row) for row in instances],
            "keepAwake": keep_awake, "runningKnown": running_known, "appliedRevision": "r1"}


def serve(monkeypatch, doc):
    calls = []

    def call(method, path, **kwargs):
        calls.append((method, path))
        return doc

    monkeypatch.setattr(engine_threads, "_call", call)
    return calls


def rows(doc=None):
    return {row["instanceId"]: row for row in (doc or chat_engines.control_listing())["engines"]}


def test_defaults_follow_the_roster_and_engine_only_drivers_start_off(root):
    """기본 instance 는 그 CLI 의 로스터 에이전트가 있을 때만 켬이다(기본 켬) - 없는 드라이버 · 엔진 전용 드라이버는 꺼짐으로 **싣는다**(빼지 않는다)."""
    got = chat_engines.control_listing()
    assert set(got) == {"revision", "engines", "keepAwake"} and got["keepAwake"] is None
    by = rows(got)
    assert set(by) == set(chat_engines.DEFAULT_DRIVERS) | {"hub-claude-work"}               # 기본 표 + 독립 폴더의 둘째 계정 `claude-work`
    assert {iid for iid, row in by.items() if row["enabled"]} == {"claudeAgent", "hub-claude-work", "codex", "antigravity"}
    for iid in chat_engines.DEFAULT_DRIVERS:
        row = by[iid]
        assert row == {"instanceId": iid, "driver": iid, "displayName": None, "homePath": None, "enabled": row["enabled"], "account": "default"}
    assert by["hub-claude-work"]["account"] == "second" and by["hub-claude-work"]["driver"] == "claudeAgent"


def test_a_fresh_install_lists_every_engine_off(root):
    for doc in roster.list_agents():
        roster.delete_agent(doc["id"])
    assert not any(row["enabled"] for row in chat_engines.control_listing()["engines"])


@pytest.mark.parametrize("code", ["not_installed", "signed_out"])
def test_known_setup_block_disables_chat_until_it_recovers(root, monkeypatch, code):
    blocked = True

    def installation(doc, *, cached_only, entry):
        assert cached_only
        return not (blocked and doc["id"] == "codex" and code == "not_installed"), None

    def auth(doc, entry, *, fresh, probe, stale_ok):
        assert not probe and stale_ok
        state = "unauthenticated" if blocked and doc["id"] == "codex" and code == "signed_out" else "unknown"
        return agent_status.AuthEvidence(agent_status.AuthStatus(state, "official"))

    monkeypatch.setattr(agent_status, "installation", installation)
    monkeypatch.setattr(agent_status, "auth_status", auth)
    first = chat_engines.control_listing()
    row = rows(first)["codex"]
    assert row["enabled"] is False and row["refusal"]["code"] == code
    listed = chat_engine.listing()
    assert next(a for a in listed["installed"] if a["agentId"] == "codex")["refusal"] == row["refusal"]
    assert engine_threads.target_for("codex") == (None, row["refusal"])
    owner = chat_engines.set_switch("codex", {"enabled": True})
    assert owner["agents"]["codex"]["refusal"] == row["refusal"]
    assert next(e for e in owner["engines"] if e["instanceId"] == "codex")["useInChat"] is True

    # 끈 사람에게는 설치나 로그인을 되풀이해 청하지 않는다 - Chat 은 이 목록으로 `Sign in` 을 세운다
    chat_engines.set_switch("codex", {"enabled": False})
    assert next(a for a in chat_engine.listing()["installed"] if a["agentId"] == "codex")["refusal"]["code"] == "disabled"
    chat_engines.set_switch("codex", {"enabled": True})

    blocked = False
    next_listing = chat_engines.control_listing()
    assert next_listing["revision"] != first["revision"]
    assert rows(next_listing)["codex"]["enabled"] is True
    assert "refusal" not in rows(next_listing)["codex"]
    assert chat_engine.listing()["revision"] != listed["revision"]
    assert engine_threads.target_for("codex")[0] is not None


def test_a_sign_in_the_server_ended_refuses_new_work_but_keeps_its_chats_on_their_engine(root, tmp_path, monkeypatch):
    """끄면 그 계정의 대화가 말없이 다른 공급자로 넘어간다 - 켠 채로 두어야 그 대화가 로그아웃과 `Sign in` 을 보인다."""
    credential = tmp_path / "home" / ".codex" / "auth.json"
    credential.parent.mkdir(parents=True, exist_ok=True)
    credential.write_text("synthetic", encoding="utf-8")
    os.utime(credential, (1_700_000_000, 1_700_000_000))
    monkeypatch.setattr("backend.accounts.identity._default_folder", lambda vendor: tmp_path / "home" / f".{vendor}")
    # 이 세계는 로그인 판정을 끼워 준다 - 실제 판정이 이 표를 먼저 읽는 것은 `test_ended_sign_ins.py` 가 잰다
    monkeypatch.setattr(agent_status, "auth_status", lambda doc, *args, **kwargs: agent_status.AuthEvidence(
        agent_status.AuthStatus("unauthenticated", "server") if ended_sign_ins.ended_at(doc) else agent_status.AuthStatus("unknown", "none")))
    ended_sign_ins.clear()
    feedback = listing(instances=[{"checkedAt": "2026-12-02T01:00:00Z", "status": "error", "auth": "unauthenticated", "authEnded": True}])
    serve(monkeypatch, feedback)
    try:
        chat_engines.read_engine()
        refusal = next(a for a in chat_engines.chat_installed() if a["agentId"] == "codex")["refusal"]
        assert refusal["code"] == "signed_out"
        assert engine_threads.target_for("codex") == (None, refusal)
        row = rows()["codex"]
        assert row["enabled"] is True and "refusal" not in row
        assert rows()["claudeAgent"]["enabled"] is True

        feedback["instances"][0].update(checkedAt="2026-12-02T01:05:00Z", status="ready", auth="authenticated", authEnded=False)
        chat_engines.read_engine()
        assert next(a for a in chat_engines.chat_installed() if a["agentId"] == "codex")["refusal"] is None
    finally:
        ended_sign_ins.clear()


def test_endpoint_key_state_is_separate_from_cli_sign_in(root, monkeypatch):
    doc = roster.get_agent("codex")
    monkeypatch.setattr(agent_status, "auth_status", lambda *args, **kwargs: agent_status.AuthEvidence(
        agent_status.AuthStatus("unauthenticated", "endpoint_key")))
    assert chat_engines.setup_refusal(doc) is None


def test_a_signed_out_second_account_does_not_disable_the_default(root, monkeypatch):
    account("claude-team", root)
    monkeypatch.setattr(agent_status, "auth_status", lambda doc, *args, **kwargs: agent_status.AuthEvidence(
        agent_status.AuthStatus("unauthenticated" if doc["id"] == "claude-team" else "unknown", "official")))
    by_id = rows()
    assert by_id["hub-claude-team"]["refusal"]["code"] == "signed_out"
    assert by_id["claudeAgent"]["enabled"] is True


def test_one_ready_roster_agent_keeps_a_shared_instance_on(root, monkeypatch):
    roster.save_agent(base_doc("agy-2", "antigravity", name="Agy 2"))
    monkeypatch.setattr(agent_status, "installation", lambda doc, **kwargs: (doc["id"] != "agy", None))
    assert rows()["antigravity"]["enabled"] is True
    installed = {a["agentId"]: a for a in chat_engines.chat_installed()}
    assert installed["agy"]["refusal"]["code"] == "not_installed"
    assert installed["agy-2"]["refusal"] is None


def test_engine_feedback_joins_readiness_without_a_callback_or_an_admission_block(root, monkeypatch):
    doc = roster.get_agent("codex")
    at = "2026-12-02T01:00:00Z"
    feedback = listing(instances=[{"checkedAt": at, "status": "warning", "auth": "unauthenticated"}])
    calls = serve(monkeypatch, feedback)
    chat_engines.read_engine()
    assert agent_readiness.readiness(doc, {}, runs=[]) == {
        "state": "offline", "reason": "The chat engine reports this account is signed out", "source": "engine", "at": at,
    }
    assert agent_readiness.readiness(doc, {}, runs=[], official={
        "checked_at": "2026-12-02T02:00:00Z", "logged_in": True,
    })["source"] == "check"
    assert next(a for a in chat_engines.chat_installed() if a["agentId"] == "codex")["refusal"] is None
    assert calls == [("GET", chat_engines.LISTING_PATH)]

    feedback["instances"][0].update(status="ready", auth="authenticated")
    chat_engines.read_engine()
    failed_turn = {"structure_id": "agent_codex", "status": "failed", "timestamp": "2026-12-02T00:00:00Z"}
    assert agent_readiness.readiness(doc, {}, runs=[failed_turn])["source"] == "engine"
    assert agent_readiness.readiness(doc, {}, runs=[failed_turn])["state"] == "ready"
    assert agent_readiness.readiness(doc, {"usage_limit": {"reset_at": at}}, runs=[])["source"] == "usage"
    assert agent_readiness.readiness(doc, {"logged_in": False}, runs=[])["source"] == "login"

    feedback["instances"][0].update(status="error", message="Private provider output")
    chat_engines.read_engine()
    assert agent_readiness.readiness(doc, {}, runs=[]) == {
        "state": "failing", "reason": "The chat engine reports an instance error", "source": "engine", "at": at,
    }
    assert agent_readiness.readiness(doc, {}, runs=[{
        "structure_id": "agent_codex", "status": "ok", "timestamp": "2026-12-02T02:00:00Z",
    }])["source"] == "turn"

    monkeypatch.setattr(engine_threads, "_call", _down)
    chat_engines.read_engine()
    assert agent_readiness.readiness(doc, {}, runs=[])["source"] == "none"


def test_a_second_account_is_a_hub_instance_on_its_folder_and_never_the_default(root):
    folder = account("claude-team", root)
    row = rows()["hub-claude-team"]
    assert row == {"instanceId": "hub-claude-team", "driver": "claudeAgent", "displayName": "Claude Code (claude-team)", "homePath": str(folder),
                   "enabled": True, "account": "second"}
    assert rows()["claudeAgent"]["enabled"] is True                                         # 기본 계정은 그대로다


def default_folder_account(aid, root, tmp_path):
    """기본 폴더(`~/.claude`)에 둔 D173 계정 - 폴더 · 환경 이름 · 자격 참조가 모두 그 폴더다(하나라도 어긋나면 account_unavailable 로 거절된다)."""
    from backend import atomic_io, storage
    from backend.accounts import store as accounts

    account(aid, root)
    home = tmp_path / "home" / ".claude"
    home.mkdir(parents=True, exist_ok=True)
    path = storage.root() / "config" / "agent-accounts" / f"{aid}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["engine"]["env"] = {"CLAUDE_CONFIG_DIR": str(home)}
    doc["account"].update(config_dir=str(home), credentials_ref=str(home / ".credentials.json"))
    atomic_io.write_json(path, doc)
    accounts.remember_verified_identity(doc, frozenset({("email", f"{aid}@example.test")}))
    return home


def test_an_account_on_the_default_folder_is_the_default_instance(root, tmp_path):
    default_folder_account("claude-home", root, tmp_path)
    info = chat_engines.engine_driver(roster.get_agent("claude-home"))
    assert info == {"driver": "claudeAgent", "home": None, "harness": None, "refusal": None}   # 거절이 아니라 기본 instance 다
    assert "hub-claude-home" not in rows()


def test_switches_turn_engines_off_by_listing_them_and_change_the_revision(root):
    before = chat_engines.control_listing()
    out = chat_engines.set_switch("codex", {"enabled": False})
    after = chat_engines.control_listing()
    assert rows(after)["codex"]["enabled"] is False and after["revision"] != before["revision"]
    assert next(e for e in out["engines"] if e["instanceId"] == "codex")["useInChat"] is False
    chat_engines.set_switch("codex", {"enabled": True})
    assert rows()["codex"]["enabled"] is True


def test_an_isolated_or_disabled_agent_does_not_switch_its_engine_on(root):
    roster.delete_agent("agy")
    roster.save_agent(base_doc("agy", "antigravity", harness_mode="isolated"))
    assert rows()["antigravity"]["enabled"] is False
    doc = roster.get_agent("codex")
    roster.save_agent({**doc, "enabled": False})
    assert rows()["codex"]["enabled"] is False


def test_reconnecting_a_provider_turns_its_default_instance_on_but_keeps_a_use_in_chat_off(root, monkeypatch):
    from backend.accounts import identity
    monkeypatch.setattr(identity, "status", lambda *a, **kw: {"logged_in": False})
    """Providers 의 Sign in · Remove from Nabla 는 로스터의 `enabled` 만 쓴다(`agent_catalog.set_enabled`). 스위치 파일에 그 instance 의 줄이 없으면
    다시 이은 기본 instance 는 켬이다(기본 켬 - 엔진은 그 줄로 기본 설정의 instance 를 켠다, D705). 사람이 Chat settings 에서 끈 `Use in Chat` 은
    끊었다 다시 이어도 꺼짐이다 - 잇기는 스위치를 쓰지 않는다."""
    def connect(on):
        roster.save_agent({**roster.get_agent("codex"), "enabled": on})

    connect(False)
    assert rows()["codex"]["enabled"] is False
    connect(True)
    assert rows()["codex"]["enabled"] is True and "codex" not in chat_engines.read_store()["engines"]
    chat_engines.set_switch("codex", {"enabled": False})
    connect(False)
    connect(True)
    assert rows()["codex"]["enabled"] is False and chat_engines.read_store()["engines"]["codex"] == {"enabled": False}


def test_added_instances_come_from_the_engine_and_start_off_until_agent_hub_turns_them_on(root, monkeypatch):
    calls = serve(monkeypatch, listing(instances=[{"instanceId": "gemini_cli", "driver": "acpRegistry", "kind": "added", "displayName": "Gemini CLI"},
                                                  {"instanceId": "opencode_work", "driver": "opencode", "kind": "added", "displayName": "OpenCode work"}],
                                       drivers=["claudeAgent", "codex", "antigravity", "acpRegistry"]))
    by = rows()
    assert calls == [("GET", chat_engines.LISTING_PATH)]
    assert set(by) == {"claudeAgent", "hub-claude-work", "codex", "antigravity", "gemini_cli", "opencode_work"}  # 기본은 엔진이 기본 instance 를 가진 드라이버만이다
    assert by["gemini_cli"] == {"instanceId": "gemini_cli", "driver": "acpRegistry", "displayName": None, "homePath": None, "enabled": False,
                                "account": "added"}
    chat_engines.set_switch("gemini_cli", {"enabled": True})
    assert rows()["gemini_cli"]["enabled"] is True
    monkeypatch.setattr(engine_threads, "_call", _down)                                      # 엔진이 닿지 않으면 마지막으로 본 것을 싣는다
    fallback = rows()
    assert set(fallback) == {"claudeAgent", "hub-claude-work", "codex", "antigravity", "gemini_cli", "opencode_work"}
    assert fallback["opencode_work"]["driver"] == "opencode" and fallback["gemini_cli"]["driver"] == "acpRegistry"   # 드라이버도 기억한다(계약 8a)
    assert fallback["gemini_cli"]["enabled"] is True and fallback["opencode_work"]["enabled"] is False


def _hub_names():
    return {e["instanceId"]: e["name"] for e in chat_engines.owner_listing()["engines"]}


def test_display_name_is_the_name_agent_hub_shows_for_every_row(root, monkeypatch):
    """플랫폼 N7 - Usage 의 Agent 칸과 Workspace Sessions 의 Agent 칸이 읽는 이름은 Agent Hub 가 그 줄에 그리는 이름과 같다(같은 `engine_name`).
    목록을 보기 전 · 읽은 뒤 · 엔진이 닿지 않을 때 모두, 기본 instance · 둘째 계정(Nabla 의 이름표) · 이름 없는 추가 instance(드라이버 이름)까지 줄마다 잰다."""
    account("claude-team", root)                                                              # 둘째 계정 `hub-claude-team`
    before = _hub_names()
    assert before and all(chat_engines.display_name(iid) == name for iid, name in before.items()), before
    assert before["hub-claude-team"] == "Claude Code (claude-team)"                           # Nabla 의 계정 이름표 - 목록을 보기 전에도
    serve(monkeypatch, listing(instances=[{"instanceId": "devReplay", "driver": "acpRegistry", "kind": "added", "displayName": "Replay (dev)"},
                                          {"instanceId": "hub-claude-team", "driver": "claudeAgent", "kind": "second", "displayName": "Claude Agent (engine)"},
                                          {"instanceId": "claudeAgent", "driver": "claudeAgent", "kind": "default", "displayName": "Claude Agent"},
                                          {"instanceId": "opencode_work", "driver": "opencode", "kind": "added", "displayName": None}]))
    hub = _hub_names()
    assert {"devReplay", "hub-claude-team", "claudeAgent", "opencode_work"} <= set(hub)
    for iid, name in hub.items():
        assert chat_engines.display_name(iid) == name, iid
    assert hub["devReplay"] == "Replay (dev)"
    assert hub["opencode_work"] == "OpenCode"                                                 # 이름 없는 추가 instance 는 그 드라이버의 이름
    assert hub["hub-claude-team"] == "Claude Code (claude-team)"                              # 엔진의 이름이 아니라 Nabla 의 이름표
    assert hub["claudeAgent"] == "Claude"                                                     # 기본 instance 는 드라이버 이름
    monkeypatch.setattr(engine_threads, "_call", _down)
    down = _hub_names()                                                                       # 엔진이 닿지 않는 읽기도 마지막으로 본 이름을 쓴다
    for iid, name in down.items():
        assert chat_engines.display_name(iid) == name, iid
    assert down["devReplay"] == "Replay (dev)" and down["opencode_work"] == "OpenCode"
    assert chat_engines.display_name("someone-else") == "someone-else"
    assert chat_engines.display_name("") == "" and chat_engines.display_name(None) == ""


def test_one_namer_reads_the_roster_once_for_every_name_it_gives(root, monkeypatch):
    """플랫폼 N7 수정 2 - `display_namer()` 하나는 로스터를 한 번만 읽고 instance 마다 이름을 한 번 짓는다. 이름은 `display_name` 과 같다."""
    account("claude-team", root)
    reads = []
    real = roster.list_agents
    monkeypatch.setattr(roster, "list_agents", lambda *a, **kw: reads.append(1) or real(*a, **kw))
    expected = {iid: chat_engines.display_name(iid) for iid in ("hub-claude-team", "claudeAgent", "codex", "someone-else")}
    reads.clear()
    name = chat_engines.display_namer()
    for _ in range(50):
        assert {iid: name(iid) for iid in expected} == expected
    assert expected["hub-claude-team"] == "Claude Code (claude-team)"
    assert len(reads) == 1
    assert name("") == "" and name(None) == ""
    assert chat_engines.display_namer()("codex") == expected["codex"] and len(reads) == 1   # 둘째 계정이 아니면 로스터를 읽지 않는다


def test_one_namer_reads_the_roster_once_across_several_second_accounts(root, monkeypatch):
    """플랫폼 N7 수정 3 - 둘째 계정이 여럿인 읽기도 로스터를 한 번만 읽고(로스터 캐시), instance 마다 이름은 한 번만 짓는다(이름 캐시).
    두 캐시 가운데 하나만 빼도 이 시험이 깨진다 - 둘째 계정이 하나뿐인 위 시험은 한 캐시가 다른 캐시를 가렸다."""
    account("claude-team", root)
    account("codex-work", root, vendor="codex")
    seconds = ("hub-claude-team", "hub-codex-work")
    expected = {iid: chat_engines.display_name(iid) for iid in (*seconds, "claudeAgent", "codex")}
    assert expected["hub-claude-team"] == "Claude Code (claude-team)" and expected["hub-codex-work"].endswith("(codex-work)")
    reads, built = [], []
    real_list, real_name = roster.list_agents, chat_engines.engine_name
    monkeypatch.setattr(roster, "list_agents", lambda *a, **kw: reads.append(1) or real_list(*a, **kw))
    monkeypatch.setattr(chat_engines, "engine_name", lambda *a, **kw: built.append(a[0]) or real_name(*a, **kw))
    name = chat_engines.display_namer()
    for _ in range(20):
        for iid in (*seconds, "claudeAgent", "codex"):
            assert name(iid) == expected[iid]
    assert len(reads) == 1
    assert sorted(built) == sorted(expected)


def test_remembered_names_drop_rows_of_the_wrong_shape(root):
    path = chat_engines._store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": chat_engines.STORE_SCHEMA, "engines": {}, "known": {
        "drivers": None, "added": [], "names": {"devReplay": "Replay (dev)", "nabla-del": "Someone", "bad id": "x", "empty": " ", "number": 3}}}),
        encoding="utf-8")
    assert chat_engines.read_store()["known"]["names"] == {"devReplay": "Replay (dev)"}
    assert chat_engines.display_name("nabla-del") == "Del"


@pytest.mark.parametrize("instance,name", [("nabla-desk_helper", "Desk helper"), ("nabla-QA-bot", "QA bot"), ("nabla-_", "nabla-_"), ("desk_helper", "desk_helper"),
                                           ("nabla-team--shop_check", "Shop check"), ("nabla-squad--shop_check", "Shop check")])
def test_a_deleted_agent_is_named_by_the_words_of_its_id(root, instance, name):
    """지운 특화 에이전트의 instance 는 이름이 남지 않는다 - Chat 의 목록(`agentNames.ts`)과 같이 id 를 낱말로 읽고, 다른 instance 의 id 는 그대로다."""
    assert chat_engines.display_name(instance) == name


def test_local_models_are_switched_by_agent_hub_alone(root):
    assert rows()["localModel"]["enabled"] is False
    chat_engines.set_switch("localModel", {"enabled": True})
    assert rows()["localModel"]["enabled"] is True


@pytest.mark.parametrize("iid,body,status", [("codex", {"enabled": "yes"}, 400), ("codex", {"enabled": True, "x": 1}, 400),
                                             ("nabla-helper", {"enabled": True}, 404), ("../x", {"enabled": True}, 404),
                                             ("hub-nobody", {"enabled": True}, 404), ("opencode", {"enabled": True}, 409),
                                             ("cursor", {"enabled": True}, 404), ("fx", {"enabled": False}, 404)])
def test_bad_switches_are_refused(root, iid, body, status):
    with pytest.raises(EngineError) as refused:
        chat_engines.set_switch(iid, body)
    assert refused.value.status == status


def test_turning_on_an_engine_whose_agent_is_turned_off_says_to_turn_the_agent_on(root):
    roster.save_agent({**roster.get_agent("codex"), "enabled": False})
    with pytest.raises(EngineError) as refused:
        chat_engines.set_switch("codex", {"enabled": True})
    assert (refused.value.status, refused.value.code, refused.value.message) == (409, "agent_off", "Turn this agent on in Agent Hub first")


def test_turning_off_an_engine_without_an_agent_is_always_allowed(root):
    chat_engines.set_switch("opencode", {"enabled": False})
    assert rows()["opencode"]["enabled"] is False


def test_antigravity_without_an_agent_starts_off_and_a_person_may_turn_it_on_for_the_engines_install(root):
    """엔진 설정의 Install Antigravity · Sign in with Google 로 들이는 판 - 로스터에 agy 에이전트가 없어도 켤 수 있고(409 no_agent 가 아니다), 켜기 전에는 꺼짐이다."""
    roster.delete_agent("agy")
    assert rows()["antigravity"]["enabled"] is False
    owner = {e["instanceId"]: e for e in chat_engines.owner_listing()["engines"]}
    assert owner["antigravity"]["useInChat"] is False and owner["antigravity"]["agents"] == []
    assert owner["antigravity"]["engineOnly"] is True                  # Codex 리뷰 P2 - Providers 의 Other providers 가 그 스위치를 싣는다
    view = chat_engines.set_switch("antigravity", {"enabled": True})
    turned = {e["instanceId"]: e for e in view["engines"]}["antigravity"]
    assert turned["useInChat"] is True and turned["enabled"] is True
    assert rows()["antigravity"]["enabled"] is True
    chat_engines.set_switch("antigravity", {"enabled": False})
    assert rows()["antigravity"]["enabled"] is False


def test_antigravity_with_a_live_agent_still_follows_that_agent(root):
    assert rows()["antigravity"]["enabled"] is True                                          # 기본 켬 - 로스터의 agy 가 살아 있다
    assert {e["instanceId"]: e for e in chat_engines.owner_listing()["engines"]}["antigravity"]["engineOnly"] is False   # 구독 줄이 그 agy 를 대표한다
    roster.save_agent({**roster.get_agent("agy"), "enabled": False})
    assert rows()["antigravity"]["enabled"] is False
    with pytest.raises(EngineError) as refused:
        chat_engines.set_switch("antigravity", {"enabled": True})
    assert (refused.value.status, refused.value.code) == (409, "agent_off")


def test_keep_awake_mirrors_the_power_switch(root):
    assert chat_engines.set_keep_awake({"enabled": True}) == {"keepAwake": True}
    assert chat_engines.control_listing()["keepAwake"] is True
    chat_engines.set_keep_awake({"enabled": False})
    assert chat_engines.control_listing()["keepAwake"] is False
    with pytest.raises(EngineError):
        chat_engines.set_keep_awake({"enabled": None})


def test_engine_driver_maps_every_cli_the_engine_has_and_refuses_the_rest(root):
    assert chat_engines.engine_driver(roster.get_agent("claude"))["driver"] == "claudeAgent"
    assert chat_engines.engine_driver(roster.get_agent("codex"))["driver"] == "codex"
    assert chat_engines.engine_driver(roster.get_agent("agy"))["driver"] == "antigravity"
    roster.save_agent(base_doc("kimi", "kimi-code"))
    none = chat_engines.engine_driver(roster.get_agent("kimi"))
    assert none["driver"] is None and none["refusal"]["message"] == chat_engines.TEAMS_ONLY_WHY
    wsl = base_doc("agy-wsl", "antigravity")
    wsl["engine"]["wsl_distro"] = "Ubuntu"
    assert chat_engines.engine_driver(wsl)["driver"] is None


def _real_catalog_rows(*ids):
    """저장소의 하네스 카탈로그(`registry/harnesses.json`)에서 그 행들을 시험 세계의 카탈로그에 더한다 - 시험 세계는 넷만 깐다."""
    from backend import atomic_io, storage

    from _paths import REPO_ROOT

    real = {row["id"]: row for row in json.loads((REPO_ROOT / "registry" / "harnesses.json").read_text(encoding="utf-8"))["harnesses"]}
    path = storage.registry_dir() / "harnesses.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["harnesses"] += [real[i] for i in ids]
    atomic_io.write_json(path, doc)
    return {i: real[i]["detect"] for i in ids}


def test_every_other_engine_cli_maps_to_its_driver_and_targets_its_default_instance(root):
    """Claude Code · Codex 밖의 CLI 는 하네스 카탈로그 행(명령 이름 ↔ `detect`)으로 엔진 드라이버를 찾고, 계정 폴더 없이 그 드라이버의 기본 instance 를 대상으로 한다."""
    command = _real_catalog_rows("opencode")["opencode"]
    doc = roster.save_agent(base_doc("my-opencode", "my-opencode", engine={"model_id": "my-opencode", "command": command}))
    assert chat_engines.engine_driver(doc)["driver"] == "opencode"
    assert chat_engine.basic_target(doc)["target"] == {"driver": "opencode", "homePath": None}


@pytest.mark.parametrize("harness", ["cursor", "kiro", "pi", "grok"])
def test_a_cli_whose_engine_driver_d685_retired_runs_in_teams_only(root, harness):
    """D685 가 엔진에서 걷은 드라이버의 CLI(Cursor · Kiro · Pi · Grok)는 엔진 드라이버가 없는 CLI(Kimi)와 같다 - 엔진 칸이 `unsupported_base` 이고, Chat 대상을
    짓지 않는다(전에는 엔진이 모르는 `{driver: "cursor"}` 를 보내 엔진 쪽에서 실패했다). 엔진 목록을 읽기 전에도 같다(기본 표에 그 드라이버가 없다)."""
    command = _real_catalog_rows(harness)[harness] if harness != "grok" else "grok"
    doc = roster.save_agent(base_doc("my-" + harness, "my-" + harness, engine={"model_id": "my-" + harness, "command": command}))
    info = chat_engines.engine_driver(doc)
    assert (info["driver"], info["refusal"]) == (None, _TEAMS_ONLY)
    target = chat_engine.basic_target(doc)
    assert (target["target"], target["refusal"]) == (None, _TEAMS_ONLY)
    installed = _installed()["my-" + harness]
    assert (installed["instanceId"], installed["driver"], installed["refusal"]) == (None, None, _TEAMS_ONLY)
    assert harness not in rows()


def test_an_old_switch_file_that_names_retired_drivers_still_reads_and_never_turns_them_on(root, monkeypatch):
    """D685 전의 엔진이 알린 드라이버를 기억한 옛 스위치 파일(`engines` · `known.drivers` 에 Cursor · Grok · fx …)도 읽힌다. 엔진이 닿지 않아 그 기억으로 줄을
    지으면 그 줄은 늘 꺼짐이다(이을 로스터 에이전트가 없고 엔진 전용도 아니다 - 엔진은 모르는 드라이버의 기본 줄을 어차피 버린다). 그 드라이버를 켜는 일은
    거절되고, 옛 스위치는 파일에서 지우지 않는다(다른 쓰기가 지나가도 남는다 - 판을 되돌려도 사람의 스위치가 그대로다). Usage · Sessions 의 옛 턴은 여전히
    그 드라이버의 이름으로 읽힌다."""
    retired = ["cursor", "grok", "kiro", "pi", "muse", "fx"]
    path = chat_engines._store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": chat_engines.STORE_SCHEMA, "keep_awake": None,
                                "engines": {"cursor": {"enabled": True}, "fx": {"enabled": True}, "codex": {"enabled": True}},
                                "known": {"drivers": ["claudeAgent", "codex", *retired], "added": [], "names": {}}}), encoding="utf-8")
    command = _real_catalog_rows("cursor")["cursor"]
    roster.save_agent(base_doc("my-cursor", "my-cursor", name="Cursor", engine={"model_id": "my-cursor", "command": command}))
    listed = rows()
    assert {iid for iid, row in listed.items() if row["enabled"]} == {"claudeAgent", "hub-claude-work", "codex"}
    assert all(listed[d]["enabled"] is False for d in retired)
    with pytest.raises(EngineError) as refused:
        chat_engines.set_switch("cursor", {"enabled": True})
    assert (refused.value.status, refused.value.code) == (409, "no_agent")
    assert _installed()["my-cursor"]["refusal"] == _TEAMS_ONLY
    chat_engines.set_switch("codex", {"enabled": False})
    assert json.loads(path.read_text(encoding="utf-8"))["engines"]["cursor"] == {"enabled": True}
    assert (chat_engines.display_name("cursor"), chat_engines.display_name("muse")) == ("Cursor", "Muse Code")
    # 엔진을 한 번 읽으면 기억이 엔진의 드라이버로 바뀌고 옛 드라이버의 줄은 사라진다 - 스위치도 더는 그 id 를 받지 않는다
    serve(monkeypatch, listing(drivers=_D685_DRIVERS))
    assert chat_engines.read_engine()[0] is not None
    assert not set(retired) & set(rows())
    with pytest.raises(EngineError) as gone:
        chat_engines.set_switch("cursor", {"enabled": False})
    assert gone.value.status == 404


def test_basic_target_sends_no_home_for_a_default_folder_account_and_the_folder_for_a_second_account(root, tmp_path):
    """기본 폴더의 계정은 기본 instance 다(`hub-*` 없음) - 대상의 homePath 는 null 이어야 엔진이 409 no_matching_instance 로 끝내지 않는다(D672 8).
    진짜 둘째 계정은 `hub-*` 의 폴더를 보낸다 - 엔진은 그 폴더가 설정된 instance 를 찾는다."""
    folder = account("claude-team", root)
    default_folder_account("claude-home", root, tmp_path)
    listed = rows()
    assert "hub-claude-home" not in listed and listed["hub-claude-team"]["homePath"] == str(folder)
    assert chat_engine.basic_target(roster.get_agent("claude-home"))["target"] == {"driver": "claudeAgent", "homePath": None}
    assert chat_engine.basic_target(roster.get_agent("claude-team"))["target"] == {"driver": "claudeAgent", "homePath": str(folder)}


def test_the_default_folder_is_the_engines_not_a_name_nabla_loaded_from_its_env_file(root, monkeypatch):
    """Nabla 의 `.env` 가 올린 `CLAUDE_CONFIG_DIR` 는 엔진에 가지 않는다(`cli_common.clean_env`) - 그 폴더의 계정은 기본 instance 가 아니라 둘째 계정이어야
    한다. Nabla 자신의 환경으로 재면 엔진의 진짜 기본 계정(`~/.claude`)을 가진 에이전트가 없다고 여겨 기본 instance 를 끄게 된다(D672 검토)."""
    from backend.executor.adapters import cli_common

    folder = account("claude-team", root)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder))
    monkeypatch.setattr(cli_common, "clean_env", lambda: {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"})
    assert rows()["hub-claude-team"]["homePath"] == str(folder)
    monkeypatch.setattr(cli_common, "clean_env", lambda: dict(os.environ))   # 사용자가 셸에 둔 이름이면 엔진도 받는다 - 그 폴더가 기본이다
    assert "hub-claude-team" not in rows()


def test_a_second_account_name_closes_its_parenthesis_and_drops_the_product_word(root):
    long = "x" * 200
    assert chat_engines._second_name({"driver": "codex", "label": long, "name": "n"}).endswith("x)")
    assert len(chat_engines._second_name({"driver": "codex", "label": long, "name": "n"})) == 120
    assert chat_engines._second_name({"driver": "claudeAgent", "label": None, "name": "Claude Code · Work"}) == "Claude Code (Work)"


def test_the_owner_listing_has_no_account_folder_and_shows_the_engines_word(root, monkeypatch):
    folder = account("claude-team", root)
    roster.save_agent(base_doc("kimi", "kimi-code"))
    serve(monkeypatch, listing(instances=[
        {"instanceId": "claudeAgent", "driver": "claudeAgent", "running": True, "pendingEnabled": False, "message": "Signed in from " + str(folder)},
        {"instanceId": "hub-claude-team", "driver": "claudeAgent", "kind": "second", "auth": "unauthenticated"}], running_known=False))
    out = chat_engines.owner_listing()
    text = json.dumps(out)
    assert "homePath" not in text and str(folder) not in json.dumps({k: v for k, v in out.items() if k != "engines"})
    assert out["engine"]["state"] == "ready" and out["runningKnown"] is False and out["appliedRevision"] == "r1"
    by = {e["instanceId"]: e for e in out["engines"]}
    assert by["claudeAgent"]["instance"]["running"] is True and by["claudeAgent"]["instance"]["pendingEnabled"] is False
    assert by["claudeAgent"]["agents"] == ["claude"] and by["hub-claude-work"]["agents"] == ["claude-work"] and by["hub-claude-team"]["agents"] == ["claude-team"]
    assert by["localModel"]["engineOnly"] is True and by["localModel"]["useInChat"] is False and by["codex"]["engineOnly"] is False
    assert out["agents"]["kimi"]["instanceId"] is None and out["agents"]["kimi"]["refusal"]["code"] == "unsupported_base"
    assert out["agents"]["claude-team"]["instanceId"] == "hub-claude-team" and out["agents"]["claude-team"]["account"] == "second"


def test_the_owner_listing_says_when_the_engine_is_not_reachable(root):
    out = chat_engines.owner_listing()
    assert out["engine"]["state"] == "unreachable" and out["engine"]["code"] == "engine_unreachable"
    assert all(e["instance"] is None for e in out["engines"])


def test_unreadable_engine_rows_are_dropped(root, monkeypatch):
    doc = listing(instances=[{"instanceId": "nabla-helper", "driver": "claudeAgent"}, {"instanceId": "ok_one", "driver": "codex", "kind": "added"},
                             {"instanceId": "bad kind", "driver": "codex"}, {"instanceId": "x2", "driver": "codex", "kind": "weird"}])
    serve(monkeypatch, doc)
    got = chat_engines.read_engine()[0]
    assert [i["instanceId"] for i in got["instances"]] == ["ok_one"]


@pytest.mark.parametrize("damage", [b'{"schema": 1, "engines": {"codex": {"enabled": false',
                                    b'{"schema": 2, "engines": {"codex": {"enabled": false}}}',
                                    b'{"schema": 1}',
                                    b'{"schema": 1, "engines": {"codex": {"enabled": "false"}}}',
                                    b'{"schema": 1, "engines": {"codex": {"enabled": 0}}}',
                                    b'{"schema": 1, "engines": {"codex": {"enabled": null}}}',
                                    b'{"schema": 1, "engines": {"codex": {}}}',
                                    b'{"schema": 1, "engines": {"codex": false}}',
                                    b'{"schema": 1, "engines": {"bad id": {"enabled": false}}}',
                                    b'{"schema": 1, "engines": {"nabla-del": {"enabled": false}}}',
                                    bytes([0xFF, 0xFE]) + b" not utf-8",
                                    b'["not", "an", "object"]'])
def test_an_unreadable_store_fails_closed_and_is_never_overwritten_by_engine_polls(root, monkeypatch, damage):
    """기존 `config/chat-engines.json` 이 깨지거나 모르는 판이 되면 기본이 켬인 엔진까지 모두 꺼짐으로 닫고, `read_engine` · `control_listing` ·
    주인 쓰기가 파일을 덮어 저장된 스위치와 `keep_awake` 를 지우지 않는다."""
    account("claude-team", root)
    chat_engines.set_switch("codex", {"enabled": False})
    chat_engines.set_keep_awake({"enabled": True})
    path = chat_engines._store_path()
    saved = path.read_bytes()
    serve(monkeypatch, listing(instances=[{"instanceId": "gemini_cli", "driver": "acpRegistry", "kind": "added", "displayName": "Gemini CLI"}]))
    path.write_bytes(damage)
    assert chat_engines.store_state()[1] == chat_engines.STORE_UNREADABLE
    assert chat_engines.read_engine()[0] is not None
    assert path.read_bytes() == damage                                         # 엔진 폴링의 `remember` 가 파일을 덮지 않았다
    ctrl = chat_engines.control_listing()
    assert ctrl["keepAwake"] is None and ctrl["engines"] and not any(row["enabled"] for row in ctrl["engines"])
    assert path.read_bytes() == damage
    owner = chat_engines.owner_listing()
    assert owner["keepAwake"] is None and not any(row["enabled"] or row["useInChat"] for row in owner["engines"])
    assert not any(a["useInChat"] for a in owner["agents"].values())
    assert path.read_bytes() == damage
    for call in (lambda: chat_engines.set_switch("codex", {"enabled": True}),
                 lambda: chat_engines.set_switch("codex", {"enabled": False}),
                 lambda: chat_engines.set_keep_awake({"enabled": False})):
        with pytest.raises(EngineError) as refused:
            call()
        assert refused.value.status == 409 and refused.value.code == "settings_unreadable"
        assert chat_engines.STORE_FILE in refused.value.message
    assert path.read_bytes() == damage
    path.write_bytes(saved)                                                    # 파일이 복구되면 저장된 스위치와 `keep_awake` 가 그대로 살아 있다
    restored = chat_engines.control_listing()
    by = rows(restored)
    assert restored["keepAwake"] is True and by["codex"]["enabled"] is False
    assert by["claudeAgent"]["enabled"] is True and by["hub-claude-team"]["enabled"] is True


def test_a_transient_store_read_error_fails_closed_without_erasing_saved_switches(root, monkeypatch):
    """잠깐의 읽기 실패(`OSError`, Windows 공유 위반 등)도 빈 판으로 열어 두지 않고 닫힌 쪽으로 답하며, 파일을 덮지 않아 복구 뒤 저장된 값이 남는다."""
    from pathlib import Path

    chat_engines.set_switch("codex", {"enabled": False})
    chat_engines.set_keep_awake({"enabled": True})
    serve(monkeypatch, listing(instances=[{"instanceId": "devReplay", "driver": "acpRegistry", "kind": "added", "displayName": "Replay (dev)"}]))
    assert chat_engines.read_engine()[0] is not None
    path = chat_engines._store_path()
    saved = path.read_bytes()
    real_read_bytes = Path.read_bytes
    blocked = [True]

    def guarded(self):
        if blocked[0] and self == path:
            raise PermissionError("sharing violation")
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    chat_engines._KNOWN_SEEN = (None, {"names": {}, "added": {}})
    ctrl = chat_engines.control_listing()
    assert not any(row["enabled"] for row in ctrl["engines"]) and ctrl["keepAwake"] is None
    assert chat_engines.display_name("devReplay") == "devReplay"               # 실패한 읽기는 이름 캐시에 박히지 않는다
    assert real_read_bytes(path) == saved
    blocked[0] = False
    after = chat_engines.control_listing()
    assert after["keepAwake"] is True and rows(after)["codex"]["enabled"] is False and rows(after)["claudeAgent"]["enabled"] is True
    assert chat_engines.display_name("devReplay") == "Replay (dev)"            # 복구 뒤 같은 파일 mtime/size 에서도 이름을 다시 읽는다


def test_embed_engine_reads_only_an_engine_page(root):
    assert chat_engine.embed_engine({"engine": "codex"}) == "codex"
    assert chat_engine.embed_engine({"engine": "add"}) == "add"
    assert chat_engine.embed_engine({"threadId": "t-1"}) is None and chat_engine.embed_engine(None) is None
    for bad in ({"engine": "nabla-helper"}, {"engine": "1x"}, {"engine": "codex", "threadId": "t-1"}, {"engine": 3}, {"engine": "a" * 65}):
        with pytest.raises(EngineError) as refused:
            chat_engine.embed_engine(bad)
        assert refused.value.status == 400


# ── 계약 4.1 의 `installed` - Agents 탭이 Agent Hub 를 비춘다(D691) ─────────────────────
#: D685 뒤의 엔진 - Cursor · Grok · Pi 의 드라이버가 없다
_D685_DRIVERS = ["claudeAgent", "codex", "opencode", "antigravity", "acpRegistry"]
#: OpenCode 드라이버를 싣지 않은 엔진 판 - Nabla 의 드라이버 표에는 있지만 이 Chat 판의 엔진은 모르는 드라이버다
_NO_OPENCODE = ["claudeAgent", "codex", "antigravity", "acpRegistry"]
_OFF = {"code": "disabled", "message": "This installed agent is turned off. Turn it on in Agent Hub."}
_TEAMS_ONLY = {"code": "unsupported_base", "message": chat_engines.TEAMS_ONLY_WHY}


def _installed(doc=None):
    return {row["agentId"]: row for row in (doc or chat_engine.listing())["installed"]}


def test_the_agent_list_mirrors_every_installed_agent_in_agent_hub_beside_the_specialized_ones(root, monkeypatch):
    """4.1 의 `installed` 는 로스터의 설치된(기본) 에이전트마다 한 줄, 로스터 차례(파일 이름 차례 - `claude-work` 가 `claude` 앞이다)다. 고르면 Nabla 가 싣는 그 instance 를 고르고, 고를 수 없는 줄은 까닭을
    든다 - 엔진 드라이버가 없는 CLI(Kimi, D685 가 드라이버를 걷은 Cursor), 꺼진 에이전트. 특화 에이전트는 `agents` 에만 서고 `installed` 의 줄은
    `agents` 에 들지 않는다(엔진은 `agents` 의 줄마다 `nabla-*` instance 를 등록한다)."""
    custom("reviewer")
    serve(monkeypatch, listing(drivers=_D685_DRIVERS))
    assert chat_engines.read_engine()[0] is not None                          # 엔진이 알린 드라이버를 기억한다 - 4.1 은 엔진을 되부르지 않는다
    command = _real_catalog_rows("cursor")["cursor"]
    roster.save_agent(base_doc("my-cursor", "my-cursor", name="Cursor", engine={"model_id": "my-cursor", "command": command}))
    roster.save_agent(base_doc("kimi", "kimi-code", name="Kimi", engine={"model_id": "kimi-code", "command": "kimi"}))
    roster.save_agent({**roster.get_agent("agy"), "enabled": False})
    got = chat_engine.listing()
    for row in got["installed"]:
        version = row.pop("accountVersion")
        assert len(version) == 64
        if row["refusal"] is None:
            target = chat_engine.basic_target(roster.get_agent(row["agentId"]))["target"]
            assert version == chat_engine.account_version(row["agentId"], row["driver"], row["agentId"], target["homePath"])
    assert got["installed"] == [
        {"agentId": "agy", "name": "Agy", "instanceId": "antigravity", "driver": "antigravity", "refusal": _OFF},
        {"agentId": "claude-work", "name": "Claude Code · Work", "instanceId": "hub-claude-work", "driver": "claudeAgent", "refusal": None},
        {"agentId": "claude", "name": "Claude", "instanceId": "claudeAgent", "driver": "claudeAgent", "refusal": None},
        {"agentId": "codex", "name": "Codex", "instanceId": "codex", "driver": "codex", "refusal": None},
        {"agentId": "kimi", "name": "Kimi", "instanceId": None, "driver": None, "refusal": _TEAMS_ONLY},
        {"agentId": "my-cursor", "name": "Cursor", "instanceId": None, "driver": None, "refusal": _TEAMS_ONLY},
    ]
    assert [row["agentId"] for row in got["agents"] if not row["builtIn"]] == ["reviewer"]
    assert all(row["instanceId"].startswith(chat_engine.NABLA_INSTANCE_PREFIX) for row in got["agents"])


def test_agent_hub_hears_the_same_reason_when_this_chat_build_has_no_engine_for_an_agent(root, monkeypatch):
    """Agent Hub 의 목록(`owner_listing`)도 4.1 `installed` 와 같은 까닭을 싣는다 - 드라이버 표에는 있지만 이 Chat 판의 엔진이 모르는 드라이버(엔진 목록에 없는
    OpenCode)의 에이전트는 instance 가 없고 `unsupported_base` 다. D685 가 걷은 드라이버(Cursor)는 이제 표에 없어 엔진 칸부터 같은 까닭이다. 거절 없이 내던 줄이라 Providers 가 `Runs in teams and routines` 를 말하지 못했다
    (Codex 리뷰 #1 P2 - D705 가 Chat 의 Agents 탭에서 `installed` 줄을 걷자 그 까닭을 말하는 곳이 없었다). 엔진이 아는 드라이버는 그대로다."""
    serve(monkeypatch, listing(drivers=_NO_OPENCODE))
    commands = _real_catalog_rows("cursor", "opencode")
    roster.save_agent(base_doc("my-cursor", "my-cursor", name="Cursor", engine={"model_id": "my-cursor", "command": commands["cursor"]}))
    roster.save_agent(base_doc("my-opencode", "my-opencode", name="OpenCode", engine={"model_id": "my-opencode", "command": commands["opencode"]}))
    agents = chat_engines.owner_listing()["agents"]
    opencode, cursor = agents["my-opencode"], agents["my-cursor"]
    assert (opencode["instanceId"], opencode["driver"], opencode["refusal"], opencode["live"]) == (None, "opencode", _TEAMS_ONLY, True)
    assert (cursor["instanceId"], cursor["driver"], cursor["refusal"], cursor["live"]) == (None, None, _TEAMS_ONLY, False)
    assert (agents["codex"]["instanceId"], agents["codex"]["refusal"]) == ("codex", None)


def test_use_in_chat_off_and_an_isolated_harness_refuse_the_row_and_change_only_the_top_revision(root, monkeypatch):
    custom("reviewer")
    serve(monkeypatch, listing(drivers=_D685_DRIVERS))
    chat_engines.read_engine()
    roster.delete_agent("agy")
    roster.save_agent(base_doc("agy", "antigravity", harness_mode="isolated"))
    before = chat_engine.listing()
    assert _installed(before)["agy"]["refusal"]["code"] == "isolated_harness" and _installed(before)["agy"]["instanceId"] is None
    chat_engines.set_switch("codex", {"enabled": False})
    after = chat_engine.listing()
    assert _installed(after)["codex"] == {"agentId": "codex", "name": "Codex", "instanceId": "codex", "driver": "codex",
                                          "accountVersion": _installed(before)["codex"]["accountVersion"],
                                          "refusal": {"code": "disabled", "message": engine_threads.NO_INSTANCE_ON}}
    assert after["revision"] != before["revision"]
    assert [(a["agentId"], a["revision"]) for a in after["agents"]] == [(a["agentId"], a["revision"]) for a in before["agents"]]
    chat_engines.set_switch("codex", {"enabled": True})
    assert chat_engine.listing()["revision"] == before["revision"]


def test_an_unreadable_switch_file_refuses_every_installed_row(root):
    chat_engines._store_path().parent.mkdir(parents=True, exist_ok=True)
    chat_engines._store_path().write_bytes(b'{"schema": 1, "engines": {"codex": {"enabled": "false"}}}')
    rows_ = _installed()
    assert set(rows_) == {"agy", "claude", "claude-work", "codex"}
    assert all(row["refusal"] is not None for row in rows_.values())
    # 까닭은 그 파일이다 - "Agent Hub 에서 켜라" 는 그 파일이 고쳐질 때까지 409 라 틀린 안내다
    assert rows_["codex"]["refusal"] == {"code": "settings_unreadable", "message": chat_engines._STORE_UNREADABLE_MESSAGE}


def test_the_installed_rows_never_call_the_engine_back(root, monkeypatch):
    """엔진이 4.1 을 부르는 중이므로 Nabla 는 엔진의 목록(6c)을 다시 읽지 않는다 - 되부르면 엔진의 한 호출 안에서 고리가 된다. 마지막으로 본 드라이버로 짓는다."""
    serve(monkeypatch, listing(drivers=_D685_DRIVERS))
    chat_engines.read_engine()

    def no_call_back(*_args, **_kwargs):
        raise AssertionError("contract 4.1 called the engine back")

    monkeypatch.setattr(chat_engines, "read_engine", no_call_back)
    assert _installed()["codex"] == {"agentId": "codex", "name": "Codex", "instanceId": "codex", "driver": "codex",
                                     "accountVersion": chat_engine.account_version("codex", "codex", "codex", None), "refusal": None}


@pytest.mark.parametrize("mode,code", [
    ("pending", "account_unverified"),
    ("self_unknown", "account_unverified"),
    ("newcomer_peer_unknown", "account_unverified"),
    ("incomparable", "account_unverified"),
    ("duplicate", "duplicate_account"),
])
def test_native_chat_account_gate_matches_uniqueness_and_recovers(root, monkeypatch, mode, code):
    from backend import roster_api
    from backend.accounts import store as accounts

    aid = "claude-pending"
    account(aid, root)
    iid = chat_engines.hub_instance_id(aid)
    serve(monkeypatch, listing(instances=[{
        "instanceId": iid, "driver": "claudeAgent", "kind": "second",
        "enabled": True, "status": "ready", "auth": "authenticated",
    }]))
    if mode == "pending":
        accounts._mark_pending_signin(aid)
    condition = {"mode": mode}
    refreshed = []
    monkeypatch.setattr(roster_api, "_refresh_status", lambda doc, **kwargs: refreshed.append(doc["id"]))
    monkeypatch.setattr(agent_status, "auth_status", lambda doc, *args, **kwargs: agent_status.AuthEvidence(
        agent_status.AuthStatus("authenticated", "official")))

    def probe(doc, *, cached_only=False, **kwargs):
        current = condition["mode"]
        if current == "self_unknown" and doc["id"] == aid:
            return frozenset(), False
        if current == "newcomer_peer_unknown" and doc["id"] == "claude-work":
            return frozenset(), False
        if current == "incomparable" and doc["id"] == "claude-work":
            return frozenset({("claude_uuid", "fixture-subject")}), True
        if current == "duplicate" and doc["id"] in (aid, "claude-work"):
            return frozenset({("email", "same@example.test")}), True
        return frozenset({("email", f"{doc['id']}@example.test")}), True

    monkeypatch.setattr(accounts, "_probe_agent_identity", probe)
    if mode == "newcomer_peer_unknown":
        accounts.forget_verified_identity(aid)      # 아직 이 신원의 주인이 아니다 - 모든 피어가 답해야 연결된다
    if mode == "duplicate":
        # 먼저 확인된 신원 소유자는 그대로 쓰고, 같은 신원으로 재로그인한 슬롯만 막는다.
        accounts.remember_verified_identity(roster.get_agent("claude-work"), frozenset({("email", "same@example.test")}))
    control = chat_engines.control_listing()
    native = rows(control)[iid]
    assert native["enabled"] is False and native["refusal"]["code"] == code
    if mode == "duplicate":
        assert rows(control)[chat_engines.hub_instance_id("claude-work")]["enabled"] is True
    assert rows(control)["codex"]["enabled"] is True
    assert next(a for a in chat_engines.chat_installed() if a["agentId"] == aid)["refusal"] == native["refusal"]
    assert engine_threads.target_for(aid) == (None, native["refusal"])
    owner = chat_engines.owner_listing()
    assert owner["agents"][aid]["refusal"] == native["refusal"]
    engine = next(e for e in owner["engines"] if e["instanceId"] == iid)
    assert engine["enabled"] is False and engine["useInChat"] is True
    assert engine["instance"]["enabled"] is True and engine["instance"]["status"] == "ready"
    assert aid in refreshed
    # 스위치를 누르는 것으로 신원 확인을 우회할 수 없다.
    assert not next(e for e in chat_engines.set_switch(iid, {"enabled": True})["engines"] if e["instanceId"] == iid)["enabled"]
    assert roster.get_agent(aid) is not None
    if mode == "pending":
        assert accounts.is_pending_signin(aid)

    condition["mode"] = "verified"
    assert accounts.enforce_unique_account(aid, fresh=True) is None
    assert not accounts.is_pending_signin(aid)
    recovered = rows()
    assert recovered[iid]["enabled"] is True and "refusal" not in recovered[iid]
    assert engine_threads.target_for(aid)[0] is not None


def test_an_account_stays_on_while_another_one_has_not_answered(root, monkeypatch):
    """한 회사의 계정 둘 - 하나의 상태 명령이 늦거나 실패해도, 로그아웃돼도, 이미 확인된 다른 계정의 스위치는 그대로다(D864)."""
    from backend.accounts import store as accounts

    aid = "claude-steady"
    account(aid, root)
    iid = chat_engines.hub_instance_id(aid)
    peer = {"answer": (frozenset(), False)}
    monkeypatch.setattr(accounts, "_probe_agent_identity", lambda doc, **kwargs: (
        peer["answer"] if doc["id"] == "claude-work" else (frozenset({("email", f"{doc['id']}@example.test")}), True)))
    assert rows()[iid]["enabled"] is True and "refusal" not in rows()[iid]
    assert accounts.enforce_unique_account(aid, fresh=True) is None
    peer["answer"] = (frozenset(), True)                                             # 답이 왔다 - 로그아웃이다
    assert rows()[iid]["enabled"] is True
    assert accounts.enforce_unique_account(aid, fresh=True) is None


def test_the_engine_lists_never_wait_for_the_model_list(root, monkeypatch):
    """엔진의 한 호출은 5초를 넘지 않아야 한다 - 모델 목록은 모든 CLI 의 로그인 확인을 기다린다(바쁜 PC 의 첫 목록이 11초였다, D864). 드라이버를 고르는 데는 선언이면 된다."""
    from backend import roster_api

    monkeypatch.setattr(roster_api, "_refresh_status", lambda doc, **kwargs: None)

    def unexpected():
        raise AssertionError("an engine list computed the model list")

    monkeypatch.setattr(storage, "list_models", unexpected)
    assert rows()["antigravity"]["enabled"] is True
    assert {a["agentId"]: a["driver"] for a in chat_engines.chat_installed()}["agy"] == "antigravity"
    assert roster.agent_class({**roster.get_agent("agy"), "provenance": {"source": "form", "origin": "agy"}}) == roster.BASE


def test_the_engine_hears_at_once_when_a_check_changes_a_switch(root, monkeypatch):
    """엔진은 목록을 10초마다 읽는다 - 확인이 끝나 켜지거나 꺼질 계정은 바로 알린다. 바뀌지 않은 확인은 알리지 않는다(D864)."""
    from backend import roster_api
    from backend.accounts import store as accounts

    known, told = {"yes": False}, []
    monkeypatch.setattr(accounts, "_probe_agent_identity", lambda doc, **kwargs: (
        (frozenset({("email", f"{doc['id']}@example.test")}), True) if known["yes"] else (frozenset(), False)))
    monkeypatch.setattr(roster_api, "_status_refresh", {})
    monkeypatch.setattr(roster_api, "_refill", lambda doc: known.update(yes=True))
    monkeypatch.setattr(roster_api, "_refill_shared", lambda doc: None)
    monkeypatch.setattr(chat_engines, "tell_engine", lambda: told.append(rows()["codex"]["enabled"]))
    codex = roster.get_agent("codex")
    assert chat_engines.setup_code(codex) == "account_unverified"
    for _ in range(2):
        assert roster_api._refresh_status(codex, urgent=True).done.wait(10)
    assert told == [True]


def test_the_engine_hears_at_once_when_the_sign_in_card_sees_the_sign_in(root, monkeypatch):
    """로그인 창의 확인(`?fresh=1`)도 스위치가 바뀌면 바로 알린다 - 엔진의 답은 기다리지 않는다. 바뀌지 않은 확인은 알리지 않는다(D864)."""
    import asyncio
    import threading

    from backend import roster_api
    from backend.accounts import store as accounts

    known, told, heard, answered = {"yes": False}, [], threading.Event(), threading.Event()
    monkeypatch.setattr(accounts, "_probe_agent_identity", lambda doc, **kwargs: (
        (frozenset({("email", f"{doc['id']}@example.test")}), True) if known["yes"] else (frozenset(), False)))
    monkeypatch.setattr(roster_api, "_refresh_status", lambda doc, **kwargs: None)

    def check(doc, *, fresh):
        known["yes"] = True
        return {"id": doc["id"], "logged_in": True, "fresh": fresh}

    def tell():
        assert answered.wait(10), "the sign-in card waited for the engine"
        told.append(rows()["codex"]["enabled"])
        heard.set()

    monkeypatch.setattr(roster_api, "agent_status", check)
    monkeypatch.setattr(chat_engines, "tell_engine", tell)
    for _ in range(2):
        assert asyncio.run(roster_api.roster_agent_status("codex", fresh=True)) == {"id": "codex", "logged_in": True, "fresh": True}
        answered.set()
    assert heard.wait(10)
    assert told == [True]


def test_the_engine_tries_a_harness_again_before_the_answer_when_a_person_asks(root, monkeypatch):
    """넣은 키나 새로 깐 Node 는 판정의 앞뒤에 보이지 않는다 - Nabla 가 띄우는 하네스(D880)는 늘 엔진에 알리고, 답을 받은 화면이 그 새 확인을 읽게 엔진이 들은 뒤에 답한다."""
    from backend import roster_api

    order = []
    monkeypatch.setattr(roster_api, "agent_status", lambda doc, *, fresh: order.append("status") or {"id": doc["id"]})
    monkeypatch.setattr(chat_engines, "tell_engine", lambda: order.append("engine"))
    monkeypatch.setattr(chat_engines, "engine_driver", lambda doc: {"driver": "acpRegistry", "home": None, "harness": "dsh", "refusal": None})
    monkeypatch.setattr(chat_engines, "setup_code", lambda doc: None)
    assert roster_api.fresh_status(roster.get_agent("codex")) == {"id": "codex"}
    assert order == ["status", "engine"]


def test_cold_native_chat_cache_is_blocked_without_synchronously_probing(root, monkeypatch):
    from backend import roster_api
    from backend.accounts import store as accounts

    waiting = {"cold": True}
    refreshed = []
    monkeypatch.setattr(roster_api, "_refresh_status", lambda doc, **kwargs: refreshed.append(doc["id"]))

    def probe(doc, *, cached_only, **kwargs):
        assert cached_only, "a Chat control poll must not start a synchronous identity probe"
        if doc["id"] == "codex" and waiting["cold"]:
            return frozenset(), False
        return frozenset({("email", f"{doc['id']}@example.test")}), True

    monkeypatch.setattr(accounts, "_probe_agent_identity", probe)
    row = rows()["codex"]
    assert row["enabled"] is False and row["refusal"]["code"] == "account_unverified"
    assert "codex" in refreshed
    waiting["cold"] = False
    assert rows()["codex"]["enabled"] is True


def test_delete_second_account_forgets_its_switch_without_touching_other_instances(root):
    aid = "claude-team"
    account(aid, root)
    iid = chat_engines.hub_instance_id(aid)
    chat_engines.apply_account_switches({iid: False, "claudeAgent": False, "codex": True, "extra_engine": False})
    chat_engines.set_keep_awake({"enabled": True})
    assert not rows()[iid]["enabled"]
    assert roster.delete_agent(aid)["deleted"] is True
    saved = chat_engines.read_store()
    assert saved["engines"] == {"claudeAgent": {"enabled": False}, "codex": {"enabled": True}, "extra_engine": {"enabled": False}}
    assert saved["keep_awake"] is True
    account(aid, root)
    assert rows()[iid]["enabled"] is True  # 새 등록이 지워진 계정의 스위치를 물려받지 않는다


@pytest.mark.parametrize("remove_owner", [False, True])
def test_shared_second_account_keeps_current_switch_when_one_registration_is_deleted(root, remove_owner):
    from backend import atomic_io
    from backend.accounts import store as accounts

    owner, alias = "aaa-team", "bbb-team"
    folder = account(owner, root)
    account(alias, root)
    doc = roster.get_agent(alias)
    doc["account"].update(config_dir=str(folder), credentials_ref=accounts.credential_ref("claude", str(folder)))
    doc["engine"]["env"]["CLAUDE_CONFIG_DIR"] = str(folder)
    atomic_io.write_json(accounts.path(alias), doc)
    owner_id, alias_id = map(chat_engines.hub_instance_id, (owner, alias))
    chat_engines.apply_account_switches({owner_id: False, alias_id: True})
    assert not rows()[owner_id]["enabled"] and alias_id not in rows()

    removed, survivor = (owner, alias) if remove_owner else (alias, owner)
    roster.delete_agent(removed)
    surviving_instance = chat_engines.hub_instance_id(survivor)
    assert chat_engines.hub_instance_id(removed) not in chat_engines.read_store()["engines"]
    assert chat_engines.read_store()["engines"][surviving_instance] == {"enabled": False}
    assert rows()[surviving_instance]["enabled"] is False


def test_default_account_removal_never_forgets_driver_switch(root, tmp_path):
    default_folder_account("native-default", root, tmp_path)
    chat_engines.apply_account_switches({"claudeAgent": False, "hub-native-default": True})
    roster.delete_agent("native-default")
    assert chat_engines.read_store()["engines"] == {"claudeAgent": {"enabled": False}}
    assert rows()["claudeAgent"]["enabled"] is False


def test_unreadable_native_switch_store_prevents_account_deletion(root):
    from backend.accounts import store as accounts

    aid = "claude-team"
    account(aid, root)
    manifest = accounts.path(aid)
    before = manifest.read_bytes()
    path = chat_engines._store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    malformed = b'{"schema":1,"engines":{"hub-claude-team":{"enabled":"false"}}}'
    path.write_bytes(malformed)
    with pytest.raises(roster.AgentNotDeleted):
        roster.delete_agent(aid)
    assert manifest.read_bytes() == before
    assert path.read_bytes() == malformed


def test_concurrent_native_switch_write_cannot_recreate_deleted_account_setting(root, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from backend import atomic_io
    from backend.accounts import store as accounts

    aid = "claude-team"
    account(aid, root)
    iid = chat_engines.hub_instance_id(aid)
    chat_engines.set_switch(iid, {"enabled": False})
    manifest = accounts.path(aid)
    switch_attempted = Event()
    deleting = Event()
    release = Event()
    unlink = atomic_io.unlink

    def pause_commit(path, *args, **kwargs):
        if path == manifest:
            deleting.set()
            assert release.wait(10)
        return unlink(path, *args, **kwargs)

    def switch():
        switch_attempted.set()
        return chat_engines.set_switch(iid, {"enabled": True})

    monkeypatch.setattr(atomic_io, "unlink", pause_commit)
    with ThreadPoolExecutor(max_workers=2) as pool:
        delete = pool.submit(roster.delete_agent, aid)
        try:
            assert deleting.wait(10)
            put = pool.submit(switch)
            assert switch_attempted.wait(10)
            assert not put.done()
        finally:
            release.set()
        assert delete.result(timeout=10)["deleted"] is True
        with pytest.raises(EngineError) as exc:
            put.result(timeout=10)
        assert exc.value.status == 404
    assert iid not in chat_engines.read_store()["engines"]


def test_the_engine_is_told_to_read_the_lists_only_when_there_is_one(root, monkeypatch):
    """사람의 쓰기 뒤에 부르는 알림이다(D848) - 엔진이 없으면 아무것도 부르지 않고, 닿지 않거나 이 길을 모르는 판이어도 조용하다."""
    calls = serve(monkeypatch, {"ok": True})
    monkeypatch.setattr(engine_threads, "configured", lambda: False)
    chat_engines.tell_engine()
    assert calls == []
    monkeypatch.setattr(engine_threads, "configured", lambda: True)
    chat_engines.tell_engine()
    assert calls == [("POST", "/api/nabla/lists/read")]
    monkeypatch.setattr(engine_threads, "_call", _down)
    chat_engines.tell_engine()


def test_clean_listing_validates_usage_limits_and_strips_extra_fields(root, monkeypatch):
    """엔진 목록의 `usageLimits` 는 읽은 시각과 유효한 창(id · label · usedPercent · resetsAt)만 받고, 잘못된 창과 메일·조직 번호·리셋권은 버린다."""
    raw = listing(instances=[
        {
            "instanceId": "claudeAgent", "driver": "claudeAgent", "kind": "default",
            "usageLimits": {
                "checkedAt": "2026-12-31T04:50:00.000Z",
                "email": "secret-owner@example.test",
                "organizationId": "org_secret_12345",
                "credentialFingerprint": "fp-secret-999",
                "resetCredits": {"availableCount": 2},
                "windows": [
                    {"id": "five_hour", "label": "Session", "usedPercent": 12.5, "resetsAt": "2026-12-31T09:00:00.000Z", "email": "bad@example.test"},
                    {"id": "seven_day", "label": "Weekly", "usedPercent": 70, "resetsAt": "2027-01-03T13:00:00.000Z"},
                    {"id": "seven_day_sonnet", "label": "Weekly · Sonnet", "usedPercent": 40},
                    {"id": "bad_pct_high", "label": "Bad", "usedPercent": 101},
                    {"id": "bad_pct_bool", "label": "Bad", "usedPercent": True},
                    {"id": "bad_pct_str", "label": "Bad", "usedPercent": "50"},
                    {"id": "bad_reset", "label": "Bad", "usedPercent": 20, "resetsAt": "not-a-timestamp"},
                    {"id": "", "label": "Empty id", "usedPercent": 10},
                    "not-a-dict",
                ],
            },
        },
        {
            "instanceId": "hub-claude-work", "driver": "claudeAgent", "kind": "second",
            "usageLimits": {
                "checkedAt": "2026-12-31T04:50:00.000Z",
                "unavailable": {"reason": "probeFailed"},
                "windows": [{"id": "seven_day", "label": "Weekly", "usedPercent": 70}],
            },
        },
    ])
    cleaned = chat_engines._clean_listing(raw)
    assert cleaned is not None
    by = {row["instanceId"]: row for row in cleaned["instances"]}
    assert by["claudeAgent"]["usageLimits"] == {
        "checkedAt": "2026-12-31T04:50:00.000Z",
        "windows": [
            {"id": "five_hour", "label": "Session", "usedPercent": 12.5, "resetsAt": "2026-12-31T09:00:00.000Z"},
            {"id": "seven_day", "label": "Weekly", "usedPercent": 70.0, "resetsAt": "2027-01-03T13:00:00.000Z"},
            {"id": "seven_day_sonnet", "label": "Weekly · Sonnet", "usedPercent": 40.0},
        ],
    }
    assert "usageLimits" not in by["hub-claude-work"]
    serve(monkeypatch, raw)
    owner = chat_engines.owner_listing()
    serialized = json.dumps(owner)
    assert "secret-owner@example.test" not in serialized
    assert "org_secret_12345" not in serialized
    assert "fp-secret-999" not in serialized
    assert "resetCredits" not in serialized


def test_accounts_the_engine_says_take_no_work_are_known_by_their_roster_id(root, monkeypatch):
    """다 찼거나 회사가 거절한 계정(D906) - 최근에 이 데이터 폴더에서 들은 답만 믿고, 엔진이 답하지 않으면 아무 계정도 막지 않는다."""
    now = [1000.0]
    monkeypatch.setattr(chat_engines.time, "monotonic", lambda: now[0])
    until = "2026-12-31T09:00:00.000Z"
    answer = listing(instances=[
        {"closed": {"why": "limit", "until": until}},
        {"instanceId": "claudeAgent", "driver": "claudeAgent"},
        {"instanceId": "hub-claude-work", "driver": "claudeAgent", "kind": "second", "closed": {"why": "refused", "until": None, "email": "secret-owner@example.test"}},
        {"instanceId": "antigravity", "driver": "antigravity", "closed": {"why": "tired", "until": until}},
    ])
    assert chat_engines.closed_accounts() == {}
    serve(monkeypatch, answer)
    chat_engines.read_engine()
    closed = {"codex": {"why": "limit", "until": until}, "claude-work": {"why": "refused", "until": None}}
    assert chat_engines.closed_accounts() == closed

    now[0] += chat_engines._CLOSED_TTL + 1
    assert chat_engines.closed_accounts() == {}
    chat_engines.read_engine()
    assert chat_engines.closed_accounts() == closed
    monkeypatch.setattr(engine_threads, "_call", _down)
    chat_engines.read_engine()
    assert chat_engines.closed_accounts() == {}
