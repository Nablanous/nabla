"""계정의 이름(D884) - 첫 계정이든 더한 계정이든 이름표 하나를 같은 길로 붙이고, 이름 말고는 아무것도 바뀌지 않는다.

세계는 채팅 엔진 시험의 것(`_chat_engine_world.world` - 첫 계정 `claude`, 이름표가 이름에만 있는 옛 등록 `claude-work`, `codex`, `agy`)에 저장소의 진짜 CLI 표와 계정 파일
하나(`claude-2`)를 더한 것이다. 이름을 바꾸는 동안 벤더 CLI 에 누구인지 묻으면 시험이 깨진다.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import threading

import pytest
from starlette.testclient import TestClient

from _agent_specs import base_doc
from _chat_engine_world import account, custom, engine_down, world
from _paths import REPO_ROOT
from backend import (agent_catalog, approval_policy, atomic_io, availability, chat_engine, chat_engine_leads, chat_engines, engine_threads, harness_catalog,
                     harness_probe, repository_edit, roster, storage)
from backend.accounts import names, store
from backend.executor.adapters.cli_common import ProcResult
from backend.main import create_app


def write(path, **change):
    """켜진 계정을 저장하는 길(`save_agent`)은 벤더에 누구인지 묻으므로 시험의 등록은 파일로 고친다."""
    atomic_io.write_json(path, {**json.loads(path.read_text(encoding="utf-8")), **change})


@pytest.fixture
def desk(tmp_path, monkeypatch):
    root = world(tmp_path, monkeypatch)
    monkeypatch.setattr(engine_threads, "_call", engine_down)
    shutil.copy(REPO_ROOT / "registry" / harness_catalog.CATALOG_FILE, storage.registry_dir())
    write(roster.agent_path("claude"), name="Claude Code")
    write(roster.agent_path("codex"), name="Codex")
    account("claude-2", root)
    write(store.path("claude-2"), name="Claude Code · Account 2", account={**store.get("claude-2")["account"], "label": "Account 2"})
    monkeypatch.setattr(agent_catalog, "detections", lambda *_: {"installed": [
        {"id": hid, "name": name, "location": distro or "Local", "distro": distro, "binary": hid, "path": f"/fake/{hid}"}
        for hid, name, distro in (("claude", "Claude Code", None), ("codex", "Codex", None), ("claude", "Claude Code", "Ubuntu"))], "distros": [], "errors": []})
    return root


def rename(aid, name):
    def asked(*args, **kwargs):
        raise AssertionError("a name is no reason to ask the vendor who is signed in")

    with pytest.MonkeyPatch.context() as sealed:
        sealed.setattr(store, "_probe_agent_identity", asked)
        return names.rename(aid, {"name": name})


def rest(aid):
    """이름과 이름표를 뺀 등록 전부, 확인된 신원의 기록, Chat 이 그 계정을 가려내는 열쇠."""
    doc = roster.get_agent(aid)
    kept = {key: value for key, value in doc.items() if key != "name"}
    if isinstance(kept.get("account"), dict):
        kept["account"] = {key: value for key, value in kept["account"].items() if key != "label"}
    row = next(row for row in chat_engines.chat_installed() if row["agentId"] == aid)
    return kept, store._identity_state(doc), {key: value for key, value in row.items() if key != "name"}


def titles():
    return {agent["id"]: agent["title"] for row in agent_catalog.snapshot()["installed"] for agent in row["agents"]}


def engine_name(iid):
    return next(row["displayName"] for row in chat_engines.control_listing()["engines"] if row["instanceId"] == iid)


@pytest.mark.parametrize("aid, was, head", [("claude", "Claude Code", "Claude Code"), ("claude-2", "Account 2", "Claude Code"),
                                            ("claude-work", "Work", "Claude Code"), ("codex", "Codex", "Codex")])
def test_every_account_takes_a_name_the_same_way_and_nothing_else_changes(desk, aid, was, head):
    before = rest(aid)
    assert titles()[aid] == was
    assert rename(aid, "  Lab  ")["name"] == f"{head} · Lab"
    assert titles()[aid] == names.given(roster.get_agent(aid)) == "Lab"
    assert rest(aid) == before
    if aid == "claude-2":
        assert store.get(aid)["account"]["label"] == "Lab" and not roster.agent_path(aid).exists()
    else:
        assert "account" not in roster.get_agent(aid) and not store.path(aid).exists()


def test_the_first_account_goes_back_to_its_first_name(desk):
    before = json.loads(roster.agent_path("claude").read_text(encoding="utf-8"))
    rename("claude", "Lab")
    assert rename("claude", "claude code")["name"] == "Claude Code"
    assert json.loads(roster.agent_path("claude").read_text(encoding="utf-8")) == before


def test_a_name_typed_with_the_cli_in_front_is_the_same_name(desk):
    assert rename("claude-2", "Claude Code · Lab")["account"]["label"] == "Lab"
    assert rename("claude", "claude code · Home · Study")["name"] == "Claude Code · Home · Study"
    assert names.given(roster.get_agent("claude")) == "Home · Study"


def test_a_name_belongs_to_one_account_of_a_cli(desk):
    rename("claude", "Lab")
    for taken in ("lab", "WORK"):
        with pytest.raises(ValueError, match=f"Another account is already named {taken}"):
            rename("claude-2", taken)
    assert titles()["claude-2"] == "Account 2"
    assert rename("claude", "lab")["name"] == "Claude Code · lab"                    # 제 이름의 대소문자를 고치는 것은 겹침이 아니다
    assert rename("codex", "Lab")["name"] == "Codex · Lab"                           # 다른 CLI 의 계정은 다른 목록이다


def test_an_account_inside_wsl_is_another_list(desk):
    roster.save_agent(base_doc("claude-ubuntu", "claude-code", name="Claude Code", surface="pty", harness_mode="inherit",
                               engine={"command": "claude", "args": ["{prompt}"], "wsl_distro": "Ubuntu"}))
    rename("claude", "Lab")
    assert rename("claude-ubuntu", "Lab")["name"] == "Claude Code · Lab"
    assert rename("claude-ubuntu", "Claude Code")["name"] == "Claude Code"
    assert roster.get_agent("claude-ubuntu")["engine"]["wsl_distro"] == "Ubuntu"


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "   "}, {"name": "x" * 81}, {"name": "two\nlines"}, {"name": 7}, {"name": None},
                                  {"name": "Lab", "config_dir": "C:/elsewhere"}, ["Lab"], None])
def test_an_odd_request_changes_nothing(desk, body):
    before = store.path("claude-2").read_bytes()
    with pytest.raises(ValueError, match="1 to 80 characters"):
        names.rename("claude-2", body)
    assert store.path("claude-2").read_bytes() == before


@pytest.mark.parametrize("typed, kept", [
    (f"La{chr(0x200B)}b", "Lab"), (f"{chr(0xFEFF)}Lab", "Lab"), (f"{chr(0x202E)}Lab{chr(0x202C)}", "Lab"), (f"Lab{chr(0x2028)}2", "Lab 2"), (f"Lab{chr(0xD800)}", "Lab"),
    (f"Lab{chr(0x3164)}", "Lab"), ("Lab   2", "Lab 2"), ("Claude Code · Claude Code · Lab", "Lab"), ("claude code · Claude Code · Lab · 2", "Lab · 2"), ("Émile 연구실", "Émile 연구실")])
def test_a_name_is_kept_as_it_is_seen(desk, typed, kept):
    """보이지 않는 글자는 남지 않는다 - 같아 보이는 두 이름이 생기지 않고, 저장할 수 없는 반쪽 글자가 요청을 깨뜨리지 않는다."""
    for aid in ("claude", "claude-2"):
        assert rename(aid, typed)["name"] == f"Claude Code · {kept}" and titles()[aid] == kept
        rename(aid, f"Free {aid}")
    rename("claude", kept)
    with pytest.raises(ValueError, match="already named"):
        rename("claude-2", typed)


@pytest.mark.parametrize("code", [0x200B, 0xFEFF, 0x2060, 0x115F, 0x1160, 0x2800, 0x3164, 0xFFA0, 0xD800, 0xDFFF, 0xA0])
def test_a_name_nobody_can_see_is_refused(desk, code):
    for aid in ("claude", "claude-2"):
        with pytest.raises(ValueError, match="1 to 80 characters"):
            rename(aid, chr(code) * 3)
    assert titles()["claude"] == "Claude Code" and titles()["claude-2"] == "Account 2"


def test_only_an_account_is_renamed_here(desk):
    custom("bug_finder", name="Bug Finder")
    roster.save_agent(base_doc("hermes", "claude-code", name="Hermes · home", surface="pty", engine={"command": "hermes", "args": ["-p", "home", "{prompt}"]}))
    before = {aid: roster.agent_path(aid).read_bytes() for aid in ("bug_finder", "hermes")}
    for aid, said in (("bug_finder", "not an account"), ("nobody", "not an account"), ("../claude", "not an account"), ("hermes", "the profile"),
                      ("claude-2", "other than Claude Code")):
        with pytest.raises(ValueError, match=said):
            rename(aid, "Claude Code" if aid == "claude-2" else "Lab")
    assert {aid: roster.agent_path(aid).read_bytes() for aid in before} == before
    assert store.get("claude-2")["account"]["label"] == "Account 2"


# ── Chat 의 이름 ─────────────────────────────────────────────────────────────
def test_chat_calls_the_first_account_as_it_calls_the_others(desk):
    """이름을 붙이지 않은 첫 계정은 엔진이 부르던 대로다 - 이미 쓰는 사람의 Chat 은 그대로다."""
    assert engine_name("claudeAgent") is None and engine_name("hub-claude-2") == "Claude Code (Account 2)"
    first = chat_engines.control_listing()["revision"]
    rename("claude", "Lab")
    listed = chat_engines.control_listing()
    assert listed["revision"] != first and engine_name("claudeAgent") == "Claude Code (Lab)"
    shown = {row["instanceId"]: row["name"] for row in chat_engines.owner_listing()["engines"]}
    assert shown["claudeAgent"] == chat_engines.display_name("claudeAgent") == "Claude Code (Lab)" and shown["codex"] == "Codex"
    assert chat_engine.account_label(roster.get_agent("claude")) == "Lab"
    rename("claude", "Claude Code")
    assert engine_name("claudeAgent") is None and chat_engines.display_name("claudeAgent") == "Claude"
    assert chat_engine.account_label(roster.get_agent("claude")) == "Claude Code"


@pytest.mark.parametrize("name", ["Claude", "My Claude", "Claude Code (local)", "Claude Code - Lab", "Lab · Claude Code"])
def test_a_name_from_before_does_not_reach_chat(desk, name):
    write(roster.agent_path("claude"), name=name)
    assert engine_name("claudeAgent") is None and titles()["claude"] == name


def test_two_registrations_of_the_first_account_keep_the_plain_name(desk):
    atomic_io.write_json(roster.agent_path("claude-fast"), base_doc("claude-fast", "claude-code", name="Claude Code · Fast"))
    assert [agent["agentId"] for agent in chat_engines._accounts()[0]["claudeAgent"]] == ["claude-fast", "claude"]
    assert engine_name("claudeAgent") is None
    write(roster.agent_path("claude"), enabled=False)
    assert engine_name("claudeAgent") == "Claude Code (Fast)"


# ── 이름을 바꾸는 동안 도는 것 ─────────────────────────────────────────────────
@pytest.mark.parametrize("aid", ["claude", "claude-2"])
def test_a_save_that_is_still_running_does_not_undo_a_new_name(desk, monkeypatch, aid):
    """켜진 계정의 저장은 벤더에 누구인지 묻는 동안 길어진다. 이름 바꾸기는 그 저장이 끝나기를 기다렸다가 그 위에 적는다."""
    opened = roster.get_agent(aid)
    done, early, real = threading.Event(), [], store._probe_agent_identity
    other = threading.Thread(target=lambda: (names.rename(aid, {"name": "Lab"}), done.set()))

    def thinking(row, **kwargs):
        if not other.ident:
            other.start()
            early.append(done.wait(0.5))
        return real(row, **kwargs)

    monkeypatch.setattr(store, "_probe_agent_identity", thinking)
    roster.save_agent({**opened, "description": "changed on the agent page", "base_version": repository_edit.version_of(opened)})
    other.join(20)
    after = roster.get_agent(aid)
    assert early == [False] and done.is_set()
    assert (after["name"], after["description"]) == ("Claude Code · Lab", "changed on the agent page")


@pytest.fixture
def connection_test(desk, monkeypatch):
    """`Test connection` 한 번 - CLI 는 부르지 않는다. `meanwhile` 은 모델이 답하는 동안 일어나는 일이다."""
    monkeypatch.setattr(harness_probe, "COST_DOOR", None)
    monkeypatch.setattr(harness_probe, "_version_text", lambda *args, **kwargs: "2.1.283 (Claude Code)")
    monkeypatch.setattr(harness_catalog, "installed_path", lambda command, *args, **kwargs: f"/fake/{command}")
    monkeypatch.setattr(availability, "auth_probe_state", lambda *args, **kwargs: True)

    def run(aid, ok, meanwhile):
        waiting = [meanwhile]

        async def answer(args, *, cwd, env, timeout=None, **kwargs):
            if waiting:
                waiting.pop()()
            return ProcResult(0, harness_probe.PROBE_TOKEN, "", 0.1) if ok else ProcResult(1, "", "the CLI stopped", 0.1)

        monkeypatch.setattr(harness_probe, "run_cli", answer)
        return asyncio.run(harness_probe.probe_agent_async(aid))

    return run


@pytest.mark.parametrize("ok", [True, False])
@pytest.mark.parametrize("aid", ["claude", "claude-2"])
def test_a_new_name_during_a_connection_test_keeps_both(connection_test, aid, ok):
    assert connection_test(aid, ok, lambda: names.rename(aid, {"name": "Lab"}))["ok"] is ok
    after = roster.get_agent(aid)
    assert after["name"] == "Claude Code · Lab" and names.given(after) == "Lab" and after["last_probe"]["ok"] is ok


@pytest.mark.parametrize("ok", [True, False])
def test_any_other_change_during_a_connection_test_still_refuses_the_result(connection_test, ok):
    def meanwhile():
        write(roster.agent_path("claude"), description="changed on another page")
        names.rename("claude", {"name": "Lab"})

    with pytest.raises(repository_edit.DocumentConflict):
        connection_test("claude", ok, meanwhile)
    after = roster.get_agent("claude")
    assert (after["name"], after["description"]) == ("Claude Code · Lab", "changed on another page") and not after.get("last_probe")


def test_a_new_name_does_not_restart_a_team_chat(desk):
    """팀장의 지침이 계정을 사람이 붙인 이름으로 부르면, 이름을 바꿀 때마다 그 계정이 든 팀의 대화가 다시 열린다."""
    custom("reviewer")
    chat_engine.write_setting("reviewer", enabled=True)

    def team(sid, lead):
        nodes = [{"id": nid, "kind": "agent", "agent_ref": ref, "role": {"title": nid.title()}, "role_prompt": f"Do the {nid} work."}
                 for nid, ref in (("lead", lead), ("check", "claude-2"))]
        atomic_io.write_json(storage.structures_dir() / f"{sid}.json", {
            "meta": {"id": sid, "name": sid.title(), "description": "Reviews a change"}, "graph": {"nodes": nodes, "edges": [{"from": "lead", "to": "check"}]}})
        return chat_engine_leads.team_agent_id(sid)

    def seen():
        listed = chat_engine.listing()
        rows = {row["agentId"]: row for row in listed["agents"]}
        return listed["revision"], {aid: (rows[aid]["revision"], chat_engine.find(aid).instructions) for aid in teams}, rows

    teams = [team("alpha", "claude"), team("beta", "reviewer")]
    first, running, _ = seen()
    assert all("Claude Code" in text and "Account 2" not in text for _, text in running.values())
    rename("claude", "Lab")
    second, still, rows = seen()
    assert still == running and second != first                                       # 도는 것은 그대로고, 목록은 새 이름을 받으러 온다
    assert rows[teams[0]]["leadName"] == "Claude Code · Lab"
    rename("claude-2", "Second")
    third, still, _ = seen()
    assert still == running and third != second


# ── 문 ───────────────────────────────────────────────────────────────────────
URL = "/api/agent-catalog/accounts/{}/name"


@pytest.mark.human_api            # 실제 브라우저 세션 - 기본 Bearer 주입 대신 쿠키로 요청한다
@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_a_session_renames_in_every_approval_mode_and_a_token_never_does(desk, mode):
    from tests.conftest import TEST_API_TOKEN

    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})
    with TestClient(create_app()) as client:
        for aid in ("claude", "claude-2"):
            before = roster.get_agent(aid)
            refused = client.put(URL.format(aid), json={"name": "Lab"}, headers={"Authorization": "Bearer " + TEST_API_TOKEN})
            assert refused.status_code == 403 and refused.json()["needs"] == "session" and "browser session" in refused.json()["detail"], refused.text
            assert roster.get_agent(aid) == before
            done = client.put(URL.format(aid), json={"name": f"Lab {aid}"})
            assert done.status_code == 200, done.text
            assert {a["id"]: a["title"] for r in done.json()["installed"] for a in r["agents"]}[aid] == f"Lab {aid}"
        for aid, name, said in (("claude", "Lab claude-2", "already named"), ("ghost", "Lab", "not an account"), ("claude-2", "", "1 to 80")):
            bad = client.put(URL.format(aid), json={"name": name})
            assert bad.status_code == 400 and said in bad.json()["detail"], bad.text
