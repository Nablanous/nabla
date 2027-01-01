"""Cursor 와 Grok 이 화면에서 Grok Build 하나가 된 뒤의 판정(D862).

실제 레지스트리의 사본으로 돌고 CLI 는 하나도 띄우지 않는다(판과 도움말은 시험이 준다). 값은 2026-12-25 에 실제 실행 파일로 잰 것이다:
`grok 1.0.116 (…)` · `grok 2.0.25 (…, public 1.0.116) [unified]` · `cursor-agent` 의 2026.12.23-045d656, 새 설치 스크립트가 만드는 `agent-host-<판>-<기종>` 이름.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
from dataclasses import replace

import pytest

from _grok_cli import home, run, values, ws  # noqa: F401 - 격리된 시험용 홈과 작업 폴더
from _optional import needs_seed_roster
from _paths import REPO_ROOT
from backend import agent_catalog, agent_setup, availability, composite, grok_build, harness_acp, harness_catalog, harness_probe
from backend import model_discovery, repository_edit, roster, runs_api, storage
from backend.agent_installers import CATALOG, SWITCH_COMMANDS
from backend.executor.adapters import acp_cli

OLD, NEW = "grok 1.0.116 (d45bc0d81417)\n", "grok 2.0.25 (d45bc0d81417, public 1.0.116) [unified]\n"
NEW_PROGRAM = "/home/p/.grok/downloads/agent-host-2.0.25-linux-x64"


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """이 PC 의 모양 - `paths` 는 깔린 명령, `version` 은 `grok --version` 의 답이다."""
    registry = tmp_path / "registry"
    shutil.copytree(REPO_ROOT / "registry", registry, ignore=shutil.ignore_patterns("roster"))
    (registry / "roster").mkdir()
    grok = tmp_path / "bin" / "grok"
    grok.parent.mkdir()
    grok.write_bytes(b"x")
    state = {"paths": {}, "version": OLD, "asked": 0, "grok": str(grok), "registry": registry}

    def version(command, env, cwd):
        assert command == str(grok), f"grok 말고는 판을 묻지 않는다: {command}"
        state["asked"] += 1
        return state["version"]

    monkeypatch.setattr(storage, "registry_dir", lambda: registry)
    monkeypatch.setattr(agent_catalog, "_SCAN_CACHE", None)
    monkeypatch.setattr(agent_catalog, "wsl_distros", lambda: [])
    monkeypatch.setattr(agent_catalog.hostpath, "refresh_path", lambda: None)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda command: state["paths"].get(command))
    monkeypatch.setattr(harness_probe, "_version_text", version)
    grok_build.forget_versions()
    yield state
    grok_build.forget_versions()


def _rows(refresh=True):
    data = agent_catalog.snapshot(refresh)
    return {r["id"]: r for r in data["installed"]}, {r["id"]: r for r in data["available"]}


def _after_cursor():
    """Cursor 를 이어받은 것 - 옛 CLI 가 깔려 있지 않아도 온다."""
    after = agent_catalog.snapshot(True)["successors"]["cursor"]
    assert (after["id"], after["name"], after["docs"]) == ("grok", "Grok Build", "https://docs.grok.com/build/whats-new")
    return {key: after[key] for key in ("ready", "agent_id")}


def _register(state, aid, **changes):
    doc = {"id": aid, "name": "Cursor", "runtime": "cli", "surface": "headless", "engine": {"command": "cursor-agent", "headless": {"args": ["--print", "{prompt}"]}},
           "provenance": {"source": "harness-catalog"}, "source": roster.USER_SOURCE, **changes}
    (state["registry"] / "roster" / f"{aid}.json").write_text(json.dumps(doc), encoding="utf-8")
    return doc


@pytest.mark.parametrize("rid", ["grok-cli", "grok-acp"])
@pytest.mark.parametrize("name,listed", [("grok-5-beta", True), ("grok-5-beta", False), ("grok-other", False)])
def test_grok_saved_max_reaches_the_adapter_even_before_discovery(pc, home, ws, monkeypatch, rid, name, listed):
    """저장한 팀은 발견 전에도 모델과 강도를 그대로 싣는다. 새로 강도를 고를 때는 현재 목록을 따른다."""
    _register(pc, "saved", name="Saved", engine={"model_id": rid, "submodel": name}, harness={"effort": "max"})
    if listed:
        model_discovery.note_grok_models(f"Available models:\n  - {name}\n")
    entry = next(r for r in roster.model_rows() if r["id"] == rid)
    assert (name in entry["submodels"]) is listed
    team = {"graph": {"nodes": [{"id": "n", "kind": "agent", "agent_ref": "saved", "transport": "headless"}]}}
    resolved = composite.resolve_agents(team, catalog={rid: entry})
    node = resolved["graph"]["nodes"][0]
    assert node["model"] == {"id": rid, "submodel": name} and node["effort"] == "max"
    assert availability.run_preflight(resolved, [{**entry, "available": True}]) == ([], [])
    problem = runs_api._solo_effort_problem(resolved, "max", [entry])
    if listed:
        assert problem is None
    else:
        assert "supported: low, medium, high" in problem

    if rid == "grok-cli":
        args = run(monkeypatch, ws, node)["args"]
    else:
        args = []

        async def capture(argv, **kwargs):
            args.extend(argv)
            raise acp_cli.acp.AcpStartError("stop here")

        monkeypatch.setattr(acp_cli.acp.AcpConnection, "open", capture)
        asyncio.run(acp_cli.AcpCLIAdapter(entry).call("p", node, ws, permission="full"))
    assert values(args, "-m") == [name]
    assert values(args, "--reasoning-effort") == ["max"]


# ── 이름 ────────────────────────────────────────────────────────────────
def test_the_product_calls_it_grok_build_and_keeps_the_stored_ids(pc):
    assert harness_catalog.get("grok")["name"] == "Grok Build"
    assert harness_catalog.get("cursor")["name"] == "Cursor"                      # 옛 CLI 를 쓰는 사람이 알아보는 이름이다
    assert next(r["name"] for r in CATALOG if r["id"] == "grok") == "Grok Build"


@needs_seed_roster
def test_the_shipped_agent_is_called_grok_build_and_keeps_its_id():
    seed = json.loads((REPO_ROOT / "registry" / "roster" / "grok.json").read_text(encoding="utf-8"))
    assert (seed["id"], seed["name"]) == ("grok", "Grok Build")


def test_an_agent_added_before_the_rename_reads_with_the_new_name(pc):
    """자동 등록이 옛 표의 이름으로 적은 파일은 업데이트가 고쳐 쓰지 않는다 - 읽을 때 맞추고, 파일은 그대로다."""
    engine = {"model_id": "grok-cli"}
    _register(pc, "grok", name="Grok", description="Grok on this machine (C:/x/grok.exe).", engine=engine)
    path = pc["registry"] / "roster" / "grok.json"
    before = path.read_bytes()
    agent = roster.get_agent("grok")
    assert (agent["id"], agent["name"], agent["description"]) == ("grok", "Grok Build", "Grok Build on this machine (C:/x/grok.exe).")
    assert path.read_bytes() == before
    roster.save_agent({**agent, "enabled": False}, base_version=repository_edit.version_of(agent))       # 읽은 판으로 저장된다(충돌이 아니다)
    assert roster.get_agent("grok")["enabled"] is False


@pytest.mark.parametrize("changes", [
    {"name": "My Grok"},
    {"name": "Grok", "provenance": {"source": "form"}},
    {"name": "Grok", "engine": {"model_id": "xai-api"}},
    {"name": "Grok", "engine": {"command": "other"}},
])
def test_a_name_the_person_chose_is_left_alone(changes):
    doc = {"id": "mine", "description": "Grok on this machine.", "engine": {"model_id": "grok-cli"}, "provenance": {"source": "harness-catalog"}, **changes}
    assert grok_build.named(doc) is doc


def test_a_broken_agent_file_is_read_as_it_is():
    for doc in ([], {"name": "Grok"}, {"name": "Grok", "engine": "x", "provenance": []}):
        assert grok_build.named(doc) is doc


# ── `cursor-agent` 라는 이름이 새 프로그램일 때 ──────────────────────────────
def test_the_new_program_is_told_by_the_file_the_name_leads_to(tmp_path):
    assert grok_build.is_new_program(NEW_PROGRAM)
    assert grok_build.is_new_program("/home/p/.local/bin/cursor-agent", NEW_PROGRAM)
    assert not grok_build.is_new_program("/home/p/.local/share/cursor-agent/versions/2026.12.23-045d656/cursor-agent")
    assert not grok_build.is_new_program(None) and not grok_build.is_new_program("")
    target, link = tmp_path / "agent-host-2.0.25-linux-x64", tmp_path / "cursor-agent"
    target.write_bytes(b"x")
    try:
        os.symlink(target, link)
    except OSError:
        pytest.skip("이 계정은 링크를 만들지 못한다")
    assert grok_build.is_new_program(str(link))


def test_a_person_who_never_had_cursor_does_not_get_a_cursor_agent(pc):
    pc["paths"] = {"cursor-agent": NEW_PROGRAM, "grok": pc["grok"]}
    pc["version"] = NEW
    assert "cursor" not in {r["id"] for r in harness_catalog.scan()}
    assert {a["id"] for a in harness_catalog.adopt_all()["added"]} == {"grok"}
    installed, available = _rows()
    assert "cursor" not in installed and "cursor" not in available
    with pytest.raises(ValueError, match="is Grok Build. Add that instead"):
        agent_catalog.set_enabled("cursor", None, True)
    assert roster.get_agent("cursor") is None


def test_a_cursor_agent_someone_already_uses_keeps_its_row_on_the_new_program(pc):
    _register(pc, "cursor")
    pc["paths"] = {"cursor-agent": NEW_PROGRAM}
    assert {r["id"]: r["status"] for r in harness_catalog.scan()} == {"cursor": harness_catalog.IN_ROSTER}
    installed, _ = _rows()
    assert installed["cursor"]["agent_id"] == "cursor" and "renamed" not in installed["cursor"]


def test_the_old_cursor_cli_is_still_added(pc):
    pc["paths"] = {"cursor-agent": "C:/Users/p/AppData/Local/cursor-agent/cursor-agent.cmd"}
    assert [a["id"] for a in harness_catalog.adopt_all()["added"]] == ["cursor"]


@pytest.mark.parametrize("real, listed", [(NEW_PROGRAM + "\n", False), ("/home/p/.local/share/cursor-agent/versions/1/cursor-agent\n", True), (None, True)])
def test_wsl_follows_the_link_inside_the_distribution(pc, monkeypatch, real, listed):
    """Windows 에서는 배포판의 링크를 풀 수 없다 - 그 안에서 푼다. 못 풀면 옛 CLI 로 본다(줄을 숨기지 않는다)."""
    from types import SimpleNamespace

    asked = []
    monkeypatch.setattr(agent_catalog, "IS_WINDOWS", True)
    monkeypatch.setattr(agent_catalog, "wsl_distros", lambda: ["Ubuntu"])
    monkeypatch.setattr(agent_catalog, "_wsl_paths", lambda distro, bins: ({"cursor-agent": "/home/p/.local/bin/cursor-agent"}, None))
    monkeypatch.setattr(agent_catalog, "_run", lambda argv: asked.append(argv) or SimpleNamespace(returncode=0 if real else 1, stdout=(real or "").encode()))
    rows = agent_catalog.snapshot(True)["installed"]
    assert [r["id"] for r in rows] == (["cursor"] if listed else [])
    assert asked == [["wsl.exe", "-d", "Ubuntu", "--exec", "readlink", "-f", "/home/p/.local/bin/cursor-agent"]]


# ── 새로 권하지 않기 ──────────────────────────────────────────────────────
def test_cursor_is_not_offered_to_someone_without_it(pc):
    _, available = _rows()
    assert "cursor" not in available and available["grok"]["install"]
    assert "cursor" not in {r["id"] for r in harness_catalog.scan(include_missing=True)}
    with pytest.raises(ValueError, match="no documented install command"):
        agent_setup.plan("cursor", "install")
    assert agent_setup.offer("cursor")["install"] is None


def test_a_cursor_agent_whose_cli_is_gone_is_still_listed_as_missing(pc):
    _register(pc, "cursor")
    assert {r["id"]: r["status"] for r in harness_catalog.scan(include_missing=True)}["cursor"] == harness_catalog.NOT_FOUND
    assert "cursor" not in _rows()[0] and _after_cursor() == {"ready": False, "agent_id": None}


# ── 옛것과 새것 ──────────────────────────────────────────────────────────
def test_the_four_people(pc):
    """처음 여는 사람 · 옛 Cursor 만 · 옛 Grok 만 · 새 Grok Build 가 있는 사람."""
    installed, _ = _rows()
    assert not {"grok", "cursor"} & set(installed)

    pc["paths"] = {"cursor-agent": "/opt/cursor-agent"}
    cursor = _rows()[0]["cursor"]
    assert _after_cursor() == {"ready": False, "agent_id": None}
    assert cursor["switch"]["command"] == "cursor-agent update --channel grok" and "version" not in cursor
    assert pc["asked"] == 0                                                        # 옛 CLI 는 띄우지 않는다(Windows 에서 몇 초다)

    pc["paths"] = {"grok": pc["grok"]}
    grok = _rows()[0]["grok"]
    assert (grok["version"], grok["switch"]["command"]) == ("1.0.116", "grok update --channel unified")
    assert _after_cursor()["ready"] is False                                       # 옛 `grok` 은 아직 이어받은 것이 아니다
    assert grok["switch"]["docs"] == "https://docs.grok.com/build/whats-new" and "Sign in first" in grok["switch"]["note"]

    pc["paths"], pc["version"] = {"grok": pc["grok"], "cursor-agent": "/opt/cursor-agent"}, NEW
    grok_build.forget_versions()
    harness_catalog.adopt_all()
    installed, _ = _rows()
    assert installed["grok"]["version"] == "2.0.25" and "switch" not in installed["grok"]
    assert _after_cursor() == {"ready": True, "agent_id": "grok"}
    assert "switch" not in installed["cursor"]                                     # 이미 새것이 있다 - 옮기기만 남았다


@pytest.mark.parametrize("answer", ["", "grok (dev build)\n"])
def test_an_unknown_version_is_not_told_to_switch(pc, answer):
    pc["paths"], pc["version"] = {"grok": pc["grok"], "cursor-agent": "/opt/cursor-agent"}, answer
    installed, _ = _rows()
    assert installed["grok"]["version"] is None and "switch" not in installed["grok"]
    assert _after_cursor()["ready"] is False


def test_the_version_is_read_once_until_the_program_changes(pc):
    pc["paths"] = {"grok": pc["grok"]}
    for _ in range(3):
        assert _rows()[0]["grok"]["version"] == "1.0.116"
    assert pc["asked"] == 1
    pc["version"] = NEW
    with open(pc["grok"], "ab") as fh:
        fh.write(b"new build")
    assert _rows()[0]["grok"]["version"] == "2.0.25" and pc["asked"] == 2
    pc["version"] = "grok 2.1.0 (x)\n"                                            # 실행기 뒤의 프로그램만 바뀌었다 - 창이 끝나면 새로 잰다
    assert agent_setup.version("grok")["version"] == "2.1.0"
    assert _rows()[0]["grok"]["version"] == "2.1.0"


# ── 갈아타기 창 ──────────────────────────────────────────────────────────
CURSOR_HELP = "Usage: agent update [options]\n\nUpdate Cursor Agent to the latest version\n"
GROK_HELP = "Check for updates or install a specific version\n\nUsage: grok update [OPTIONS]\n"


@pytest.mark.parametrize("hid, args, help_text", [
    ("cursor", ("update", "--channel", "grok"), CURSOR_HELP),
    ("grok", ("update", "--channel", "unified"), GROK_HELP),
])
def test_switching_runs_the_vendors_own_command_after_checking_it_is_known(pc, monkeypatch, hid, args, help_text):
    asked = []
    monkeypatch.setattr(agent_setup, "WINDOWS", True)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda command: f"C:/x/{command}")
    monkeypatch.setattr(agent_setup, "_help_text", lambda path, env, args=(): asked.append((path, args)) or help_text)
    plan = agent_setup.plan(hid, "switch")
    assert plan.argv == ("powershell", "-NoLogo", "-Command", SWITCH_COMMANDS[hid][0])
    assert asked == [(f"C:/x/{SWITCH_COMMANDS[hid][0].split()[0]}", args)]         # 같은 인자로 도움말만 읽는다
    assert plan.label.startswith("Switch · ") and plan.source.startswith("https://docs.grok.com/")


@pytest.mark.parametrize("answer", [
    "",                                                                             # 모르는 인자 - 0 이 아닌 코드(1.0.13 은 2 다)
    "Usage: grok [OPTIONS] [PROMPT]\n\nCommands:\n  agent   Run\n",                  # `update` 가 하위 명령이 아닌 판 - 낱말을 프롬프트로 받는다
])
def test_a_version_that_does_not_know_the_switch_runs_nothing(pc, monkeypatch, answer):
    monkeypatch.setattr(harness_catalog, "installed_path", lambda command: f"C:/x/{command}")
    monkeypatch.setattr(agent_setup, "_help_text", lambda path, env, args=(): answer)
    with pytest.raises(ValueError, match="Update it first, then try again"):
        agent_setup.plan("grok", "switch")


def test_only_the_two_old_clis_have_something_to_switch_to(pc):
    assert set(SWITCH_COMMANDS) == {"cursor", "grok"}
    with pytest.raises(ValueError, match="Install Grok Build first"):
        agent_setup.plan("grok", "switch")
    with pytest.raises(ValueError, match="nothing to switch to"):
        agent_setup.plan("codex", "switch")
    assert agent_setup.switch_offer("codex") is None


# ── 어디서 도는가 ─────────────────────────────────────────────────────────
def test_every_row_says_where_it_works_and_only_startable_ones_do(pc):
    reach = harness_catalog.works_in_table()
    assert {h for h, where in reach.items() if where == "chat"} == {"claude", "codex", "antigravity", "opencode", "dsh"}
    assert harness_catalog.CHAT_ONLY not in reach.values()
    assert {h for h, where in reach.items() if where == "teams"} == {"grok", "kimi", "hermes", "cursor"}
    assert {"copilot", "devin", "gemini", "droid", "pi", "amp", "kiro"} <= {h for h, where in reach.items() if where == "terminal"}
    assert {r["id"] for r in harness_catalog.rows()} - set(reach) == {"claude-agent-teams"}               # 띄우는 선언이 없다
    pc["paths"] = {"grok": pc["grok"], "devin": "/opt/devin"}
    installed, available = _rows()
    assert (installed["grok"]["works_in"], installed["devin"]["works_in"]) == ("teams", "terminal")
    assert (available["claude"]["works_in"], available["amp"]["works_in"]) == ("chat", "terminal")


def test_a_harness_nabla_cannot_hold_in_a_team_works_in_chat_only(pc, monkeypatch):
    monkeypatch.setitem(harness_acp.HARNESSES, "dsh", replace(harness_acp.HARNESSES["dsh"], team=None))
    assert harness_catalog.works_in_table()["dsh"] == harness_catalog.CHAT_ONLY


def test_an_agent_measured_on_this_computer_no_longer_needs_a_terminal(pc):
    harness_catalog.record_headless("devin", ["devin", "-p", "{prompt}"], when="2026-12-25")
    assert harness_catalog.works_in_table()["devin"] == "teams"
