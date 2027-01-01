"""본인의 다른 컴퓨터에서 누른 팀 · 워크플로 · 도구 · 평가 · 능력 · 루틴 · 공급자 카드를 그 대화가 도는 컴퓨터가 맡는다(D886). 에이전트 카드는 `test_away_agents.py`, 스웜과 시험은 `test_away_runs.py` 다.

누가 이 길을 못 여는지는 표 전체를 도는 `test_connect_own.py` · `test_people_computers.py` 가 재고, 여기서는 아무것도 바뀌지 않았는지와 둘이 생기지 않았는지를 잰다. 카드가 짓고 읽는 꼴은 화면의
코드(`builderDocs.js`)를 node 로 부른다. 모델도 CLI 도 뜨지 않는다.
"""
from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timedelta, timezone
import json
import re
import subprocess

import httpx
import pytest

from _builder_docs import builder_docs
from _chat_engine_world import DEEPSEEK_KEY, account, custom, deepseek_pc, engine_connection, saved_team, skill, world
from _guest_world import Person
from _optional import needs
from _own_world import Screen, connect, files_under, make_app, token, two
from backend import (atomic_io, audit, capability_suggestions, chat_engine, connection_keys, eval_store, ingress, own_computers, projects,
                     roster, script_tools, setup_requests, storage, structures_api, studio_tools)
from backend.automations import authoring, setup_proposal, store, webhook
from backend.connect_client import _ClientRelayTunnel
from backend.connect_errors import ConnectError
from backend.connect_own import Line, Question
from backend.run_manager import RunRefused

pytestmark = pytest.mark.no_api_auth

ALLOW = {"detail": "Allow Remote access for this computer there first"}
UPDATE = {"detail": "Update Nabla on that computer to use this card", "code": "update_needed"}
TEAM = {"id": "bracket_team", "name": "Bracket Team", "goal": "Design a bracket.", "lead": "claude",
        "members": [{"agent": "codex", "role": "Reviewer"}, {"agent": "claude", "role": "Designer", "task": "Design the BRACKETS-ONLY-IN-THIS-TEST part."}]}
WORKFLOW = {"id": "bracket_flow", "name": "Bracket Flow", "description": "From brief to a part.", "steps": [
    {"id": "draft", "agent": "claude", "name": "Draft", "task": "Draft it.", "after": []},
    {"id": "loads", "agent": "codex", "name": "Loads", "task": "Find the loads.", "after": []},
    {"id": "check", "agent": "codex", "name": "Check", "task": "Check it.", "after": ["draft", "loads"], "sendBack": {"to": "draft"}},
    {"id": "ship", "agent": "claude", "name": "Ship", "task": "Ship it.", "after": ["check"], "approval": "Ship this bracket?"}]}
EVAL = {"id": "fits_the_brief", "name": "Fits the brief", "description": "The part matches what was asked.", "criteria": ["Every dimension matches.", "Nothing extra was added."]}
CODE = 'def run(length: float, width: float) -> dict:\n    """Area of a plate.\n\n    length: in mm\n    width: in mm\n    """\n    if length <= 0 or width <= 0:\n        raise ValueError("A side must be positive")\n    return {"area": round(length * width, 3)}\n'
TOOL = {"id": "plate_area", "name": "Plate area", "description": "Area of a plate", "icon": "wrench", "operation": "script", "expression": CODE, "tests": [
    {"about": "2 by 3 by hand", "arguments": {"length": 2, "width": 3}, "expect": {"area": 6}},
    {"about": "5 by 7 by hand", "arguments": {"length": 5, "width": 7}, "expect": {"area": 35}},
    {"about": "Refuses a zero side", "arguments": {"length": 0, "width": 7}, "error": "positive"},
    {"about": "Refuses a zero width", "arguments": {"length": 7, "width": 0}, "error": "positive"}]}
SUGGESTION = {"version": 1, "type": "capability_suggestion", "id": "plan", "question": "Add it?", "reason": "Repeated imports",
              "items": [{"kind": "skill", "mode": "attach", "id": "review", "status": "pending", "title": "Review", "description": "Check the rows.", "icon": "layers"}]}
DECISION = {"threadId": "thread-1", "messageId": "message-1", "action": "accept", "suggestion": SUGGESTION, "selected_ids": ["review"], "target_agent_id": "editor"}


def routine(ident="morning-brief", **more) -> str:
    """대화의 에이전트가 저장한 꺼진 루틴 하나 - 돌려주는 것은 카드에 서 있을 것의 지문이다."""
    doc, errors, _ = authoring.validate({"id": ident, "name": "Morning brief", "owner": {"agent_id": "claude"}, "trigger": {"cron": "0 9 * * *", "timezone": "UTC"},
                                         "task": {"template": "Read the news."}, **more})
    assert errors == []
    authoring.create(doc, origin={"kind": "user"})
    return seen(ident)


def seen(ident="morning-brief") -> str:
    return authoring.consent_mark(store.definition(ident))


def kept(root) -> dict[str, bytes]:
    """이 컴퓨터에 저장된 것 전부 - 기록과 고친 시각은 뺀다."""
    audit.flush()
    return {path.relative_to(root).as_posix(): re.sub(rb'"updated_at": "[^"]*"', b"", path.read_bytes())
            for name in ("registry", "structures", "config", "automation-state") for path in sorted((root / name).rglob("*"))
            if path.is_file() and path.suffix != ".lock"}


def changed(root, before) -> dict:
    now = kept(root)
    return {name: now.get(name) for name in {*before, *now} if before.get(name) != now.get(name)}


class Desk:
    """부탁받는 앱 하나를 승인된 컴퓨터의 이름으로 곧바로 부른다. `lets` 는 저장하는 동안 승인을 다시 물을 때마다의 답이고, 다 쓰면 승인된 채다."""

    def __init__(self, app, docs, root):
        self.app, self.docs, self.root, self.lets, self.answers = app, docs, root, [], []
        device = ingress.Device("laptop-key", "dev_laptop", "Laptop", lambda: self.lets.pop(0) if self.lets else True)
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=own_computers._Asked(app, device)), base_url="http://127.0.0.1")

    async def __call__(self, path, body=None, **params):
        answer = await (self.http.get("/api/chat-cards/" + path, params=params) if body is None else self.http.post("/api/chat-cards/" + path, json=body))
        self.answers.append(answer.text)
        return answer.status_code, answer.json()

    def team(self, plan=TEAM, opens=()):
        return {"team": self.docs("workflowDocument" if "steps" in plan else "teamDocument", plan), "opens": list(opens)}

    def rubric(self, **over):
        return {"definition": self.docs("evalDefinition", {**EVAL, **over})}

    def writes(self, mark):
        """카드마다의 저장 하나와, 저장하는 동안 승인을 몇 번 묻는가."""
        return {"teams": (self.team({**TEAM, "lead": "editor", "members": [{"agent": "codex", "role": "Reviewer"}, {"agent": "editor", "role": "Editor"}]}, opens=["editor"]), 2), "tools": (TOOL, 2), "evals": (self.rubric(), 1), "evals/attach": ({"eval": "tidy", "target": "agent", "targetId": "editor"}, 1),
                "capability": (DECISION, 1), "routines/morning-brief/on": ({"seen": mark}, 1), "routines/morning-brief/run": ({"seen": mark}, 2)}


@pytest.fixture
def docs(tmp_path):
    return builder_docs(tmp_path)


@pytest.fixture
async def desk(docs, tmp_path, monkeypatch):
    """`docs` 가 먼저다 - `deepseek_pc` 가 PATH 의 node 를 가짜로 바꾼다. 붙일 것(`editor` · `review` · `tidy`)과 꺼진 루틴 하나가 있다."""
    root = deepseek_pc(tmp_path, monkeypatch)
    app = make_app(tmp_path / "nabla", monkeypatch)
    custom("editor", description="Edits PRIVATE-DESCRIPTION things")
    chat_engine.set_switches("editor", {"enabled": True})
    skill("review")
    eval_store.save(docs("evalDefinition", {**EVAL, "id": "tidy", "name": "Tidy"}), create=True)
    found = Desk(app, docs, root)
    async with found.http:
        yield found


@pytest.fixture
def fired(desk, monkeypatch):
    """루틴의 실행은 시작하는 데까지만 - 지문은 진짜 규칙이 재고, 도는 것은 `test_agent_routines.py` 가 잰다."""
    started = []

    async def fire(ident, *, seen=None, recheck=None):
        authoring.still_seen(store.definition(ident), seen)
        recheck()
        started.append(ident)
        return {"status": "started", "run_id": "2026-secret-run", "reason": None}
    monkeypatch.setattr(desk.app.state.routine_scheduler, "fire", fire)
    return started


# ── 끝에서 끝까지 ─────────────────────────────────────────────────────────────────────
@needs("backend.toolsmith")
async def test_what_the_laptop_pressed_is_on_the_desk_pc_once(tmp_path, monkeypatch, docs):
    async with two(tmp_path, monkeypatch) as pc:
        root = world(tmp_path, monkeypatch)
        custom("editor")
        skill("review")
        mark, cards = routine(), Desk(pc.there, docs, root)

        async def press(path, body):
            return await pc.ask("POST", "/chat-cards/" + path, json=body)
        twice = {"tools": TOOL, "evals": cards.rubric(), "evals/attach": {"eval": EVAL["id"], "target": "agent", "targetId": "editor"}, "capability": DECISION,
                 "routines/morning-brief/on": {"seen": mark}}
        for path, body in twice.items():
            first = await press(path, body)
            assert first[0] in (200, 201), (path, first)
            assert await press(path, body) == first, path                           # 답을 잃은 화면이 다시 보내도 같은 것이다
        for plan in (TEAM, WORKFLOW):
            body = cards.team(plan)
            assert [await press("teams", body) for _ in range(2)] == 2 * [(201, {"id": plan["id"]})]
            assert await press("teams/check", {"team": body["team"]}) == (200, {"same": True})
            taken = await press("teams", cards.team({**plan, "name": "Another"}))
            assert (taken[0], "code" in taken[1]) == (409, False)                    # 같은 이름의 다른 것이다 - 문의 말(`code`)로 읽히지 않는다
        assert await press("evals/attach", {"eval": EVAL["id"], "target": "team", "targetId": "bracket_flow"}) == (200, {"id": EVAL["id"]})

        assert (studio_tools.read("plate_area")["name"], eval_store.load(EVAL["id"])["display_name"]) == ("Plate area", "Fits the brief")
        assert roster.get_agent("editor")["harness"]["skills"] == ["review.md"] and roster.get_agent("editor")["harness"]["evals"] == [EVAL["id"]]
        assert store.definition("morning-brief")["enabled"] is True and storage.get_structure("bracket_team")["meta"]["name"] == "Bracket Team"
        assert docs("holds", storage.get_structure("bracket_flow"), docs("workflowDocument", WORKFLOW))

        # 어느 컴퓨터에서 눌렀는지, 무엇을 만들었는지 그 컴퓨터의 기록에 한 번씩 남는다
        assert audit.flush()
        lines = {kind: [json.loads(line["detail"]) if "detail" in line else line["agent"] for line in audit.read(kind=kind, data_root=root) if line["actor"] == {"type": "device", "id": "Laptop"}]
                 for kind in ("team_created", "tool_saved", "eval_created", "capability_applied", "routine_turned_on")}
        assert lines == {"team_created": [{"team": "bracket_flow"}, {"team": "bracket_team"}], "tool_saved": [{"tool": "plate_area"}], "eval_created": [{"eval": EVAL["id"]}],
                         "capability_applied": 2 * ["editor"], "routine_turned_on": [{"routine": "morning-brief"}]}
        # 일의 글은 릴레이에도, 보는 컴퓨터에도 없다
        assert b"BRACKETS-ONLY" in files_under(root) and b"BRACKETS-ONLY" not in files_under(tmp_path / "here", tmp_path / "here-connect", tmp_path / "relay")


# ── 저장이 일어나지 않는 자리 ───────────────────────────────────────────────────────────
async def test_a_computer_that_lost_its_approval_changes_nothing(tmp_path, monkeypatch, docs):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        root = world(tmp_path, monkeypatch)
        custom("editor")
        skill("review")
        mark = routine()
        req = setup_requests.ask_create(
            {"id": "setup-req", "name": "Setup req", "agentId": "claude", "task": "Review changes.", "runsIn": "chat",
             "permission": "auto", "everyMinutes": 60, "timezone": "UTC"},
            origin={"kind": "agent", "source": "chat_engine", "agent_id": "codex", "thread_id": "thread-1"}, by="codex", turn_on=True)
        req_mark = setup_requests.get(req)["mark"]
        agent_plan = {"type": "agent_changes", "threadId": "t", "messageId": "m-refused", "action": "preview",
                      "proposedAt": "2099-01-01T00:00:00Z", "changes": [{"id": "editor", "action": "edit", "description": "Other"}]}
        agent_accept = {**agent_plan, "action": "accept", "versions": {"editor": capability_suggestions.decide(agent_plan)["rows"][0]["version"]}}
        cards = Desk(pc.there, docs, root)
        asked = [("POST", path, {"json": body}) for path, (body, _) in cards.writes(mark).items()] + [
            ("POST", "capability", {"json": agent_plan}), ("POST", "capability", {"json": agent_accept}),
            ("GET", f"setup-requests/{req}", {}), ("POST", f"setup-requests/{req}/approve", {"json": {"seen": req_mark}}),
            ("POST", f"setup-requests/{req}/decline", {"json": {}}),
            ("POST", "teams/check", {"json": {"team": cards.team()["team"]}}), *(("GET", path, {}) for path in ("models", "teams?id=bracket_team", "routines/morning-brief", "providers", "run?thread=t&item=i")),
            *(("POST", path, {"json": {"thread": "t", "item": "i"}}) for path in ("run/stop", "run/resume", "run/use")), ("POST", "swarm", {"json": {}}), ("POST", "test", {"json": {}}),
            ("POST", "crew", {"json": {"task": "x"}}), ("POST", "test-plan", {"json": {"agent": "claude"}})]
        before = kept(root)

        async def refused(code, asked=asked):
            for method, path, sent in asked:
                status, said = await pc.ask(method, "/chat-cards/" + path, **sent)
                assert (status in (403, 409), said["code"]) == (True, code), (method, path, said)
            assert changed(root, before) == {}

        await refused("not_connected")
        await connect(pc.asking, pc.asked, role="peer")                          # 에이전트에게 맡기기만 승인한 컴퓨터다
        await refused("remote_access_needed")
        await connect(pc.asking, pc.asked)
        assert (await pc.ask("GET", "/chat-cards/models"))[0] == 200
        await pc.asked.revoke_client(pc.jkt)
        await refused("client_not_approved", [asked[0], asked[1], ("GET", f"setup-requests/{req}", {}),
                                              ("POST", f"setup-requests/{req}/approve", {"json": {"seen": req_mark}}),
                                              ("POST", f"setup-requests/{req}/decline", {"json": {}}),
                                              ("POST", "capability", {"json": agent_accept})])
        await pc.asking.logout()
        await refused("not_connected")


@needs("backend.toolsmith")
async def test_an_approval_taken_back_while_saving_leaves_nothing(desk, fired):
    editor = chat_engine.owner_view("editor")
    assert editor["enabled"] and editor["delegatable"]
    mark = routine()
    req_approve = setup_requests.ask_create(
        {"id": "req-approve", "name": "Req approve", "agentId": "claude", "task": "Review changes.", "runsIn": "chat",
         "permission": "ask", "everyMinutes": 60, "timezone": "UTC"},
        origin={"kind": "agent", "source": "chat_engine", "agent_id": "codex", "thread_id": "thread-1"}, by="codex", turn_on=True)
    req_decline = setup_requests.ask_create(
        {"id": "req-decline", "name": "Req decline", "agentId": "claude", "task": "Review more.", "runsIn": "chat",
         "permission": "ask", "everyMinutes": 60, "timezone": "UTC"},
        origin={"kind": "agent", "source": "chat_engine", "agent_id": "codex", "thread_id": "thread-1"}, by="codex", turn_on=True)
    picked = {"permission": "edits", "runtime_seconds": 900}
    approve_mark = setup_requests.get(req_approve, picked=picked)["mark"]
    agent_plan = {"type": "agent_changes", "threadId": "t", "messageId": "m-revoke", "action": "preview",
                  "proposedAt": "2099-01-01T00:00:00Z", "changes": [{"id": "editor", "action": "edit", "description": "Edited"}]}
    agent_accept = {**agent_plan, "action": "accept", "versions": {"editor": capability_suggestions.decide(agent_plan)["rows"][0]["version"]}}
    writes = {
        **desk.writes(mark),
        f"setup-requests/{req_approve}/approve": ({"seen": approve_mark, "set": picked}, 2),
        f"setup-requests/{req_decline}/decline": ({}, 2),
    }
    before = kept(desk.root)
    for path, (body, asks) in [*writes.items(), ("capability", (agent_accept, 1))]:
        for nth in range(asks):
            desk.lets = [True] * nth + [False]
            assert await desk(path, body) == (403, ALLOW), (path, nth)
            assert (desk.lets, changed(desk.root, before)) == ([], {}), (path, nth)
    assert setup_requests.get(req_approve)["state"] == "pending" and setup_requests.get(req_decline)["state"] == "pending"
    assert fired == [] and chat_engine.owner_view("editor") == editor
    for path, (body, asks) in writes.items():                         # 승인된 채면 같은 부탁이 모두 된다
        desk.lets = [True] * asks
        assert (await desk(path, body))[0] in (200, 201) and desk.lets == [], path
    assert fired == ["morning-brief"] and setup_requests.get(req_approve)["state"] == "applied" and setup_requests.get(req_decline)["state"] == "declined"


async def test_a_card_this_app_does_not_know_saves_nothing(desk, fired):
    """새 판의 카드가 옛 판에 모르는 칸을 보내면 말없이 버리지 않는다 - 그대로 저장하면 사람이 본 것과 다른 것이 생긴다."""
    mark = routine()
    req = setup_requests.ask_create(
        {"id": "req-odd", "name": "Req odd", "agentId": "claude", "task": "Check.", "runsIn": "chat",
         "permission": "ask", "everyMinutes": 60, "timezone": "UTC"},
        origin={"kind": "agent", "source": "chat_engine", "agent_id": "codex", "thread_id": "thread-1"}, by="codex", turn_on=True)
    req_mark = setup_requests.get(req)["mark"]
    before, bodies = kept(desk.root), {path: body for path, (body, _) in desk.writes(mark).items()}
    flow = desk.team(WORKFLOW)
    odd = [(path, {**body, "surprise": 1}) for path, body in bodies.items() if path != "capability"]
    for change in (lambda team: team["meta"].update(owner="me"), lambda team: team["graph"]["nodes"][0].update(kind="human"), lambda team: team["graph"]["nodes"][0].update(harness_mode="isolated"),
                   lambda team: team["graph"]["nodes"][0].update(transport="pty"), lambda team: team["graph"]["edges"][0].update(script="x"), lambda team: team["policy"].update(permission="full"),
                   lambda team: team.update(evals=["tidy"]), lambda team: team["graph"].update(edges={}), lambda team: team["policy"].update(max_parallel=True),
                   lambda team: team["meta"].clear(), lambda team: team["graph"].clear(), lambda team: team["policy"].clear(), lambda team: team["graph"]["nodes"][0].pop("role"),
                   lambda team: team["graph"]["edges"][0].pop("transfer")):
        bent = copy.deepcopy(flow)
        change(bent["team"])
        odd.append(("teams", bent))
    odd += [("teams", {"team": flow["team"]}), ("teams", {**flow, "opens": "codex"}), ("tools", {**TOOL, "operation": "mcp"}), ("tools", {**TOOL, "serverId": "x"}), ("tools", {"id": "plate_area"}),
            ("evals", {"definition": {**desk.rubric()["definition"], "kind": "assertion"}}), ("evals", {"definition": {}}), ("evals/attach", {**bodies["evals/attach"], "target": "library"}),
            ("routines/morning-brief/on", {}), ("routines/morning-brief/run", {"seen": None}),
            (f"setup-requests/{req}/approve", {}), (f"setup-requests/{req}/approve", {"seen": None}),
            (f"setup-requests/{req}/approve", {"seen": req_mark, "surprise": 1}),
            (f"setup-requests/{req}/approve", {"seen": req_mark, "set": None}),
            (f"setup-requests/{req}/approve", {"seen": req_mark, "set": {"unknown": 1}}),
            (f"setup-requests/{req}/approve", {"seen": req_mark, "set": {"runtime_seconds": True}}),
            (f"setup-requests/{req}/decline", {"surprise": 1})]
    for path, body in odd:
        assert await desk(path, body) == (409, UPDATE), (path, body)
    forged = await desk("capability", {**DECISION, "surprise": 1})
    assert forged[0] == 400 and forged[1]["error"]["code"] == "invalid_request" and "code" not in forged[1]
    assert changed(desk.root, before) == {} and fired == []


# ── 팀과 워크플로 ─────────────────────────────────────────────────────────────────────
async def test_a_team_that_is_already_there_is_never_changed(desk):
    mine = desk.team()
    assert await desk("teams", mine) == (201, {"id": "bracket_team"})
    held, version = storage.get_structure("bracket_team"), structures_api.get_structure("bracket_team")["base_version"]
    other = desk.team({**TEAM, "name": "Another"})
    status, said = await desk("teams", other)
    assert (status, "code" in said) == (409, False) and storage.get_structure("bracket_team") == held
    assert await desk("teams", {**other, "team": {**other["team"], "base_version": version}}) == (409, said)          # 판을 알고 보내도 고치지 못한다
    assert await desk("teams/check", {"team": other["team"]}) == (200, {"same": False})
    assert await desk("teams/check", {"team": desk.team(WORKFLOW)["team"]}) == (404, {"detail": "Team not found"})
    status, said = await desk("teams", desk.team({**TEAM, "id": "nobodys_team", "members": [{"agent": "nobody", "role": "Reviewer"}, *TEAM["members"]]}))
    assert status in (400, 422) and "code" not in said and storage.get_structure("nobodys_team") is None


@pytest.mark.parametrize("legacy", [True, False])
async def test_team_cards_never_change_member_settings(desk, monkeypatch, legacy):
    for ident in ("checker", "printer"):
        custom(ident)
    chat_engine.write_setting("editor", enabled=True, delegatable=False)
    chat_engine.write_setting("checker", enabled=False, delegatable=True)
    before = chat_engine.settings_path().read_bytes()
    monkeypatch.setattr(chat_engine, "set_switches", lambda *_: pytest.fail("unexpected member change"))
    plan = {**TEAM, "lead": "editor", "members": [{"agent": "checker", "role": "Checker"}, {"agent": "editor", "role": "Editor"}]}
    status, said = await desk("teams", desk.team(plan, opens=["printer"]))
    assert (status, said) == (400, {"detail": "Only this team's own members can start working for other agents"})
    card = desk.team(plan, opens=["editor", "checker"] if legacy else [])
    with monkeypatch.context() as broken:
        broken.setattr(structures_api, "save_structure", lambda *_: (_ for _ in ()).throw(OSError("disk")))
        with pytest.raises(OSError):
            await desk("teams", card)
        assert storage.get_structure("bracket_team") is None
        assert chat_engine.settings_path().read_bytes() == before
    assert (await desk("teams", card))[0] == 201
    assert chat_engine.settings_path().read_bytes() == before
    assert chat_engine.owner_view("editor")["delegatable"] is True
    assert chat_engine.owner_view("checker")["delegatable"] is False


async def test_the_summary_card_reads_who_works_in_which_order(desk):
    for plan in (TEAM, WORKFLOW):
        await desk("teams", desk.team(plan))
    status, page = await desk("teams", id=["bracket_team", "bracket_flow"])
    assert status == 200 and list(page["teams"]) == ["bracket_team", "bracket_flow"]
    def drawn(doc):                                                              # 묻는 단계에는 표만 선다 - 묻는 글은 카드가 그리지 않는다
        build = desk.docs("savedBuild", doc)
        return {**build, "nodes": [{**node, "approval": bool(node.get("approval"))} for node in build["nodes"]]}
    for plan in (TEAM, WORKFLOW):
        assert drawn(page["teams"][plan["id"]]) == drawn(storage.get_structure(plan["id"]))
    assert [(node["id"], "sendBack" in node, node["approval"]) for node in drawn(page["teams"]["bracket_flow"])["nodes"]] == [
        ("draft", False, False), ("loads", False, False), ("check", True, False), ("ship", False, True)]
    assert await desk("teams", id=["gone", "bracket_team"]) == (200, {"teams": {"bracket_team": page["teams"]["bracket_team"]}})
    assert not any(text in json.dumps(page) for text in ("BRACKETS-ONLY", "role_prompt", "Find the loads", "base_version", "output.verdict", "Ship this bracket?"))


async def test_a_team_written_by_hand_is_drawn_without_what_does_not_belong_on_a_card(desk):
    await desk("teams", desk.team(WORKFLOW))
    [file] = (desk.root / "structures").rglob("bracket_flow.json")
    doc = json.loads(file.read_text(encoding="utf-8"))
    doc["graph"]["nodes"][0]["role"]["title"] = "C:/Users/somebody/briefs/bracket.md"
    doc["graph"]["edges"][-1].update(condition="'PRIVATE-WORD' in output.answer", handoff={"goal": "Ask PRIVATE-NAME"})
    atomic_io.write_json(file, doc)
    status, page = await desk("teams", id=["bracket_flow"])
    assert status == 200 and [node["role"] for node in page["teams"]["bracket_flow"]["graph"]["nodes"]][:2] == [{}, {"title": "Loads"}]
    assert not any(text in json.dumps(page) for text in ("PRIVATE", "somebody"))


# ── 도구와 평가 ──────────────────────────────────────────────────────────────────────
@needs("backend.toolsmith")
async def test_a_tool_is_proven_there_once_and_changed_only_from_the_version_the_card_read(desk, monkeypatch):
    proofs, prove = [], script_tools.prove
    monkeypatch.setattr(script_tools, "prove", lambda *args: proofs.append(1) or prove(*args))
    # 두 컴퓨터가 함께 누르거나 끊긴 화면이 다시 보내도 하나이고, 둘 다 된 것으로 듣는다
    pressed = await asyncio.gather(*(desk("tools", {**TOOL, "target_agent_id": "editor"}) for _ in range(3)))
    assert pressed == 3 * [(201, {"id": "plate_area"})] and audit.flush() and len(list(audit.read(kind="tool_saved", data_root=desk.root))) == 1
    ran, first = len(proofs), studio_tools.read("plate_area")
    assert await desk("tools", {**TOOL, "target_agent_id": "editor"}) == (201, {"id": "plate_area"}) and len(proofs) == ran      # 이미 그것이면 다시 돌리지 않는다
    assert first["attachedAgentIds"] == ["editor"] and first["provenance"]["createdBy"]["source"] == "builder" and studio_tools.read("plate_area") == first

    better = {**TOOL, "description": "Area of a flat plate"}
    for stale in (better, {**better, "baseVersion": "0" * 64}):                 # 다른 도구가 이미 그 이름을 쓰거나, 읽은 뒤로 바뀌었다
        status, said = await desk("tools", stale)
        assert (status, "code" in said) == (409, False), said
    fresh = {**TOOL, "id": "other_area"}
    for bad, status in (({**fresh, "target_agent_id": "nobody"}, 400), ({**fresh, "description": "Reads C:/Users/somebody/plate.txt"}, 400), ({**fresh, "baseVersion": "0" * 64}, 404)):
        assert (await desk("tools", bad))[0] == status, bad
    assert studio_tools.read("plate_area") == first and len(proofs) == ran       # 저장하지 못할 것이면 그 코드를 돌리지 않는다
    fixed = {**better, "baseVersion": first["version"]}
    assert await desk("tools", fixed) == (201, {"id": "plate_area"}) and await desk("tools", fixed) == (201, {"id": "plate_area"})
    assert studio_tools.read("plate_area")["description"] == "Area of a flat plate"

    wrong = {**TOOL, "id": "wrong_area", "tests": [{**TOOL["tests"][0], "expect": {"area": 7}}, *TOOL["tests"][1:]]}
    status, said = await desk("tools", wrong)
    assert status == 400 and "2 by 3" in said["detail"]                          # 까닭은 에이전트가 고칠 수 있게 그대로 온다
    assert (await desk("tools", {**TOOL, "id": "Not an id"}))[0] == 400
    with pytest.raises(KeyError):
        studio_tools.read("wrong_area")


async def test_an_eval_is_made_and_attached_once(desk):
    assert await desk("evals", desk.rubric()) == await desk("evals", desk.rubric()) == (201, {"id": EVAL["id"]})
    status, said = await desk("evals", desk.rubric(description="Something else"))
    assert (status, "code" in said) == (409, False) and eval_store.load(EVAL["id"])["description"] == EVAL["description"]
    await desk("teams", desk.team())
    for target, ident in (("agent", "editor"), ("team", "bracket_team")):
        body = {"eval": EVAL["id"], "target": target, "targetId": ident}
        assert await desk("evals/attach", body) == await desk("evals/attach", body) == (200, {"id": EVAL["id"]})
    team = storage.get_structure("bracket_team")
    assert roster.get_agent("editor")["harness"]["evals"] == [EVAL["id"]]
    assert [node["id"] for node in team["graph"]["nodes"] if node.get("evals")] == [team["graph"]["final_output"]]
    for target in ("agent", "team"):
        assert (await desk("evals/attach", {"eval": EVAL["id"], "target": target, "targetId": "nobody"}))[0] == 404


# ── 능력 ────────────────────────────────────────────────────────────────────────────
async def test_a_suggestion_is_decided_once_on_whichever_computer(desk):
    from backend import capability_suggestions

    status, done = await desk("capability", DECISION)
    assert (status, done["status"], done["agentId"]) == (200, "applied", "editor") and roster.get_agent("editor")["harness"]["skills"] == ["review.md"]
    assert capability_suggestions.decide(DECISION) == done and await desk("capability", DECISION) == (200, done)
    status, said = await desk("capability", {**{key: value for key, value in DECISION.items() if key != "target_agent_id"}, "action": "dismiss", "selected_ids": []})
    assert status == 409 and said["error"]["code"] == "conflict" and "code" not in said          # 문의 말(`code`)로 읽히지 않는다
    failed = await desk("capability", {**DECISION, "messageId": "message-2", "target_agent_id": "nobody"})
    assert failed[0] == 200 and failed[1]["status"] == "failed"


# ── 루틴 ────────────────────────────────────────────────────────────────────────────
async def test_a_routine_is_turned_on_and_run_only_as_the_card_showed_it(desk, fired):
    mark = routine()
    off = {"by": "basic:codex", "reason": "No access", "at": "2026-12-29T00:00:00+00:00", "changed": True}
    row = store.definition("morning-brief")
    atomic_io.write_json(store.path("definition", "morning-brief"), {**row, "turned_off": {**off, "extra": 1}})
    status, page = await desk("routines/morning-brief")
    assert page["routine"]["turned_off"] == {**off, "name": "Codex"}
    assert (status, page["routine"]["consent"], page["routine"]["enabled"], page["agent"]["id"]) == (200, mark, False, "claude")
    assert page["routine"]["task"] == {"template": "Read the news."} and page["routine"]["trigger"]["cron"] == "0 9 * * *" and page["team"] is None and page["project"] is None
    changed = {**store.definition("morning-brief"), "task": {"template": "Send the news to everybody."}}
    store.atomic_io.write_json(store.path("definition", "morning-brief"), changed)
    for verb in ("on", "run"):                                                   # 보고 있던 사이에 하는 일이 바뀌었다
        status, said = await desk(f"routines/morning-brief/{verb}", {"seen": mark})
        assert (status, "code" in said) == (409, False) and "read it again" in said["detail"], said
    assert store.definition("morning-brief")["enabled"] is False and fired == []
    now = {"seen": seen()}
    assert await desk("routines/morning-brief/on", now) == await desk("routines/morning-brief/on", now) == (200, {"id": "morning-brief"})
    assert (await desk("routines/morning-brief/on", {"seen": mark}))[0] == 409      # 이미 켜져 있어도, 읽은 것과 다르면 켰다고 답하지 않는다
    assert await desk("routines/morning-brief/run", now) == (200, {"status": "started", "reason": None}) and fired == ["morning-brief"]


@pytest.mark.parametrize("door", ["on", "setup"])
async def test_away_card_cannot_enable_a_decision_routine(desk, door):
    from tests.model.test_decision_tools import TOOL as DECISION_TOOL

    studio_tools.save("bug", studio_tools.ToolCreate(**DECISION_TOOL))
    mark = routine(condition={"tool": "bug", "version": studio_tools.read("bug")["version"], "text": "Review"})
    row = store.definition("morning-brief")
    if door == "on":
        status, answer = await desk("routines/morning-brief/on", {"seen": mark})
    else:
        origin = {"kind": "agent", "source": "chat_engine", "agent_id": "codex", "thread_id": "thread-1"}
        ident = setup_requests.ask_update("morning-brief", {}, origin=origin, by="codex", turn_on=True)
        _, review = await desk(f"setup-requests/{ident}")
        status, answer = await desk(f"setup-requests/{ident}/approve", {"seen": review["request"]["mark"]})
    after = store.definition("morning-brief")
    assert status == 409, (door, status, after["enabled"], "decision_consent" in after)
    assert "computer" in answer["detail"]
    assert after == row and not after["enabled"]
    if door == "setup":
        assert setup_requests.get(ident)["state"] == "pending"


async def test_a_card_says_who_turned_a_routine_off_by_the_name_known_there(desk):
    """끈 에이전트는 담당이 아닐 수 있어, 카드가 받은 담당으로는 이름을 풀지 못한다. 지워진 에이전트는 이름 없이 간다."""
    routine()
    account("claude-2", desk.root)
    row, said = store.definition("morning-brief"), {}
    for by in ("editor", "basic:claudeAgent", "basic:hub-claude-2", "somebody-deleted", "../editor", ""):
        atomic_io.write_json(store.path("definition", "morning-brief"), {**row, "turned_off": {"by": by, "reason": None, "at": "2026-12-29T00:00:00+00:00"}})
        status, page = await desk("routines/morning-brief")
        assert (status, page["agent"]["id"], page["routine"]["turned_off"]["by"]) == (200, "claude", by)
        said[by] = page["routine"]["turned_off"].get("name")
    assert said == {"editor": roster.get_agent("editor")["name"], "basic:claudeAgent": roster.get_agent("claude")["name"], "basic:hub-claude-2": "Claude Code (claude-2)",
                    "somebody-deleted": None, "../editor": None, "": None}


async def test_only_a_routine_a_chat_can_make_is_shown_and_never_its_address(desk, fired, monkeypatch):
    routine()
    imported = {**store.definition("morning-brief"), "id": "hermes-0123456789abcdef01234567"}
    imported.pop("runner")
    store.atomic_io.write_json(store.path("definition", imported["id"]), imported)
    for ident in (imported["id"], "nothing", "..%2Fmorning-brief", "Not-an-id"):
        for path, body in ((f"routines/{ident}", None), (f"routines/{ident}/on", {"seen": "x"}), (f"routines/{ident}/run", {"seen": "x"})):
            assert (await desk(path, body))[0] == (403 if "%2F" in path else 404), path
    hooked = {**store.definition("morning-brief"), "trigger": {"kind": "webhook", "hook": webhook.new_hook()}}
    store.atomic_io.write_json(store.path("definition", "morning-brief"), hooked)
    status, page = await desk("routines/morning-brief")
    assert status == 200 and page["routine"]["trigger"] == {"kind": "webhook"} and hooked["trigger"]["hook"] not in json.dumps(page)

    async def refuse(ident, **_):
        raise RunRefused("Approve this cost first", code="needs_cost_approval", status=402, payload={"approval_id": "a" * 32})
    monkeypatch.setattr(desk.app.state.routine_scheduler, "fire", refuse)
    assert await desk("routines/morning-brief/run", {"seen": seen()}) == (402, {"detail": "Approve this cost first"})


# ── 공급자, 그리고 답에 실리는 것 ─────────────────────────────────────────────────────────
async def test_which_providers_work_there_is_told_without_paths_keys_or_accounts(desk, tmp_path):
    routine()
    await desk("teams", desk.team())
    status, page = await desk("providers")
    assert status == 200 and set(page) == {"connectable", "installed", "engines", "statuses"}
    found = {row["id"]: row for row in page["connectable"]}
    assert found["dsh"]["agentId"] == "deepseek" and all(set(row) <= {"id", "name", "also", "agentId", "worksIn", "connected"} for row in page["connectable"])
    assert all(set(state) <= {"installed", "logged_in"} for state in page["statuses"].values())
    assert set(page["engines"]) == {"agents", "engines"}
    status, listed = await desk("models")
    assert status == 200 and {"claude-code", "codex"} <= {row["id"] for row in listed["models"]}
    await desk("teams", id=["bracket_team"])
    await desk("routines/morning-brief")
    said = "\n".join(desk.answers)
    for private in (DEEPSEEK_KEY, DEEPSEEK_KEY[-4:], tmp_path.name, "@example.test", "http://", "https://", "base_url", "config_dir", "\"command\"", ".env\"", "PRIVATE-DESCRIPTION", "BRACKETS-ONLY"):
        assert private not in said, private


async def test_a_model_row_written_by_hand_tells_no_path_address_or_key(desk):
    """모델 행은 사람이 손으로도 고친다. 카드가 읽는 답 셋(모델 목록 · 루틴 · 새 에이전트의 바탕)이 모두 같은 자리에서 걸러진다."""
    routine()
    file, row = desk.root / "registry" / "models.json", next(row for row in storage.list_models() if row["id"] == "claude-code")
    hidden = ["C:/Users/somebody/models/large.gguf", "/home/somebody/large.gguf", "http://10.0.0.5:9000/v1", "sk-" + "a1" * 12]
    bent = {**row, "submodels": [*row["submodels"], *hidden, "fine-model"], "submodel_labels": {**(row.get("submodel_labels") or {}), "fine-model": hidden[2], hidden[0]: "Large"},
            "api": {"format": "openai_compat", "model": hidden[2], "api_key_env": hidden[3], "base_url": hidden[2]}}
    atomic_io.write_json(file, [bent if one["id"] == bent["id"] else one for one in json.loads(file.read_text(encoding="utf-8"))])
    listed = (await desk("models"))[1]["models"]
    there = (await desk.http.get("/api/new-agents")).json()
    rows = [*listed, *(await desk("routines/morning-brief"))[1]["models"], *there["models"]]
    found = [one for one in rows if one["id"] == "claude-code"]
    assert len(found) == 3 and found[0] == found[1] == found[2]
    assert "fine-model" in found[0]["submodels"] and set(row["submodels"]) <= set(found[0]["submodels"]) and found[0]["api"] == {"format": "openai_compat", "api_key_env": None}
    said = json.dumps([rows, there])
    assert not any(text in said for text in (*hidden, "somebody", "10.0.0.5"))


# ── Routine 설정 요청(D918) ───────────────────────────────────────────────────────────
async def test_setup_request_is_reviewed_picked_approved_and_declined_from_another_computer(tmp_path, monkeypatch):
    now = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(authoring, "clock", lambda: now)
    origin = {"kind": "agent", "source": "chat_engine", "agent_id": "codex", "thread_id": "thread-1"}
    base = {"id": "morning", "name": "Morning", "agentId": "claude", "task": "Review changes.", "runsIn": "chat",
            "permission": "ask", "everyMinutes": 60, "limits": {"runtimeSeconds": 2400}, "timezone": "UTC"}
    async with two(tmp_path, monkeypatch) as pc:
        root = world(tmp_path, monkeypatch)
        custom("editor")
        ident = setup_requests.ask_create(base, origin=origin, by="codex", turn_on=True, now=now)

        # 다른 컴퓨터에서 읽고, 권한과 시간 제한을 골라 새 지문으로 승인한다.
        status, first = await pc.ask("GET", f"/chat-cards/setup-requests/{ident}")
        assert status == 200 and first["request"]["state"] == "pending" and first["request"]["before"] is None
        assert [row["id"] for row in first["agents"]] == ["claude"] and first["teams"] == [] and first["projects"] == []
        assert [row["id"] for row in first["models"]] == ["claude-code"]

        picked = {"permission": "edits", "runtime_seconds": 900}
        status, second = await pc.ask("GET", f"/chat-cards/setup-requests/{ident}?permission=edits&runtime_seconds=900")
        assert status == 200 and second["request"]["mark"] != first["request"]["mark"]
        assert second["request"]["asked_mark"] == first["request"]["mark"]
        assert second["request"]["after"]["chat"]["permission"] == "edits"
        assert second["request"]["after"]["limits"]["runtime_seconds"] == 900

        # 틀린 지문 · 옛 지문은 409, 잘못된 선택은 422, 모르는 id 는 404 이고 아무것도 쓰지 않는다.
        before = kept(root)
        for bad_body in ({"seen": "wrong"}, {"seen": first["request"]["mark"], "set": picked}, {"seen": second["request"]["mark"]}):
            status, said = await pc.ask("POST", f"/chat-cards/setup-requests/{ident}/approve", json=bad_body)
            assert (status, "code" in said) == (409, False), (bad_body, said)
        for query in ("permission=full", "runtime_seconds=900.0", "runtime_seconds=999", "runtime_seconds=true"):
            status, said = await pc.ask("GET", f"/chat-cards/setup-requests/{ident}?{query}")
            assert (status, "code" in said) == (422, False), (query, said)
        for bad_set in ({}, {"permission": "full"}, {"runtime_seconds": 999}):
            status, said = await pc.ask("POST", f"/chat-cards/setup-requests/{ident}/approve",
                                        json={"seen": second["request"]["mark"], "set": bad_set})
            assert (status, "code" in said) == (422, False), (bad_set, said)
        for method, tail, extra in (("GET", "", {}), ("POST", "/approve", {"json": {"seen": "x"}}), ("POST", "/decline", {"json": {}})):
            assert (await pc.ask(method, f"/chat-cards/setup-requests/missing{tail}", **extra))[0] == 404
        assert changed(root, before) == {}

        # 새 지문으로 승인하면 정확히 고른 값으로 켜진다.
        status, applied = await pc.ask("POST", f"/chat-cards/setup-requests/{ident}/approve",
                                       json={"seen": second["request"]["mark"], "set": picked})
        assert (status, applied) == (200, {"state": "applied"})
        saved = store.definition("morning")
        assert saved["enabled"] is True and saved["chat"]["permission"] == "edits" and saved["limits"]["runtime_seconds"] == 900

        # 두 번째 승인은 409 이고 아무것도 바뀌지 않는다.
        after_apply = kept(root)
        status, repeat = await pc.ask("POST", f"/chat-cards/setup-requests/{ident}/approve",
                                      json={"seen": second["request"]["mark"], "set": picked})
        assert (status, "code" in repeat) == (409, False) and changed(root, after_apply) == {}
        status, closed_applied = await pc.ask("GET", f"/chat-cards/setup-requests/{ident}")
        assert status == 200 and closed_applied["request"]["state"] == "applied"

        # 거절도 같은 문으로 결정하고, 루틴은 그대로 남는다.
        second_id = setup_requests.ask_update("morning", {"task": "Another task"}, origin=origin, by="codex", turn_on=True, now=now)
        before_decline = store.definition("morning")
        status, declined = await pc.ask("POST", f"/chat-cards/setup-requests/{second_id}/decline", json={})
        assert (status, declined) == (200, {"state": "declined"}) and store.definition("morning") == before_decline
        assert (await pc.ask("POST", f"/chat-cards/setup-requests/{second_id}/decline", json={}))[0] == 409
        status, closed_declined = await pc.ask("GET", f"/chat-cards/setup-requests/{second_id}")
        assert status == 200 and closed_declined["request"]["state"] == "declined"

        # 감사 줄에는 기기 이름과 루틴 · 요청 id 가 남는다.
        assert audit.flush()
        approved_audit = [json.loads(line["detail"]) for line in audit.read(kind="routine_request_approved", data_root=root)
                          if line["actor"] == {"type": "device", "id": "Laptop"}]
        declined_audit = [json.loads(line["detail"]) for line in audit.read(kind="routine_request_declined", data_root=root)
                          if line["actor"] == {"type": "device", "id": "Laptop"}]
        assert approved_audit == [{"routine": "morning", "request": ident}]
        assert declined_audit == [{"routine": "morning", "request": second_id}]

        # 30일 보관 뒤 표지 파일만 남은 닫힌 요청도 로컬과 같은 꼴로 읽힌다.
        later = now + timedelta(days=31)
        monkeypatch.setattr(authoring, "clock", lambda: later)
        setup_requests.ask_update("morning", {"task": "Trigger retention"}, origin=origin, by="codex", turn_on=True, now=later)
        status, marker = await pc.ask("GET", f"/chat-cards/setup-requests/{ident}")
        assert status == 200 and marker["request"]["state"] == "applied" and marker["request"]["after"] == {"id": "morning"}
        assert "before" not in marker["request"] and marker["agents"] == [] and marker["teams"] == [] and marker["projects"] == [] and marker["models"] == []

        # 로컬 `/api/setup-requests*` 는 다른 컴퓨터에 그대로 닫혀 있다.
        for method, path, extra in (
            ("GET", "/setup-requests", {}),
            ("GET", f"/setup-requests/{ident}", {}),
            ("POST", f"/setup-requests/{ident}/approve", {"json": {"seen": "x"}}),
            ("POST", f"/setup-requests/{ident}/decline", {"json": {}}),
        ):
            status, said = await pc.ask(method, path, **extra)
            assert status == 409 and said["code"] == "update_needed", (method, path, said)
        device = ingress.Device("laptop-key", "dev_laptop", "Laptop", lambda: True)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=own_computers._Asked(pc.there, device)), base_url="http://127.0.0.1") as direct:
            assert (await direct.get("/api/setup-requests")).status_code == 403
            assert (await direct.get(f"/api/setup-requests/{ident}")).status_code == 403
            assert (await direct.post(f"/api/setup-requests/{ident}/approve", json={"seen": "x"})).status_code == 403
            assert (await direct.post(f"/api/setup-requests/{ident}/decline", json={})).status_code == 403

        # 네 라우트 모두 이 PC 의 세션 · 토큰 · 연결 열쇠 · 채팅 엔진(에이전트) · 다른 계정에는 닫혀 있다.
        local_screen = await Screen.open(pc.there)
        process = Screen(pc.there)
        eng_key = {connection_keys.HEADER: engine_connection()}
        agent_card = {"type": "agent_changes", "threadId": "t", "messageId": "m-who", "action": "preview",
                      "proposedAt": "2099-01-01T00:00:00Z", "changes": [{"id": "editor", "action": "remove"}]}
        four = (
            ("POST", "/api/chat-cards/capability", {"json": agent_card}),
            ("GET", f"/api/chat-cards/setup-requests/{ident}", {}),
            ("POST", f"/api/chat-cards/setup-requests/{ident}/approve", {"json": {"seen": "x"}}),
            ("POST", f"/api/chat-cards/setup-requests/{ident}/decline", {"json": {}}),
        )
        for method, route, extra in four:
            assert (await local_screen(method, route, **extra))[0] == 403, route
            assert (await process(method, route, headers={"Authorization": f"Bearer {token()}"}, **extra))[0] == 403, route
            assert (await process(method, route, headers=eng_key, **extra))[0] == 403, route
        with monkeypatch.context() as conn_patch:
            conn_patch.setattr(connection_keys, "stamp_for_verified", lambda conn, raw: None)
            for kind in ("agent", "personal"):
                conn_patch.setattr(connection_keys, "verify", lambda raw, k=kind: {"id": "helper", "kind": k, "can": ["*"]})
                for method, route, extra in four:
                    assert (await process(method, route, headers={connection_keys.HEADER: "nck_" + "k" * 40}, **extra))[0] == 403, (kind, route)
        proxy = pc.asking._proxies[pc.device]
        stranger = pc.relay.token(Person("ana@example.test", "Ana Lee"))
        tunnel = _ClientRelayTunnel(relay_url=pc.relay.url, host_device_id=pc.device, host_public_key_ed25519=proxy.host_public_key_ed25519,
                                    store=pc.asking.store, get_access_token=lambda: asyncio.sleep(0, stranger))
        for method, route, extra in four:
            with pytest.raises(ConnectError):
                await Line(lambda: tunnel).ask(Question(method, route), json.dumps(extra.get("json", {})).encode() if "json" in extra else b"")


@pytest.mark.parametrize("action", ["approve", "decline"])
async def test_setup_request_approval_withdrawn_between_read_and_write_leaves_files_identical(tmp_path, monkeypatch, action):
    now = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(authoring, "clock", lambda: now)
    origin = {"kind": "agent", "source": "chat_engine", "agent_id": "codex", "thread_id": "thread-1"}
    async with two(tmp_path, monkeypatch) as pc:
        root = world(tmp_path, monkeypatch)
        ident = setup_requests.ask_create(
            {"id": "guarded-r", "name": "Guarded", "agentId": "claude", "task": "Review.", "runsIn": "chat",
             "permission": "ask", "everyMinutes": 60, "limits": {"runtimeSeconds": 3600}, "timezone": "UTC"},
            origin=origin, by="codex", turn_on=True, now=now)
        picked = {"permission": "edits", "runtime_seconds": 900}
        mark = setup_requests.get(ident, picked=picked)["mark"]
        snapshot = kept(root)

        if action == "approve":
            real_lock = setup_proposal.lock_target

            class RevokeInsideLock:
                def __init__(self, target):
                    self._inner = real_lock(target)

                def __enter__(self):
                    self._inner.__enter__()
                    pc.asked.store.revoke_client_atomic(pc.jkt)
                    return self

                def __exit__(self, *exc):
                    return self._inner.__exit__(*exc)

            with monkeypatch.context() as patch:
                patch.setattr(setup_proposal, "lock_target", RevokeInsideLock)
                status, said = await pc.ask("POST", f"/chat-cards/setup-requests/{ident}/approve", json={"seen": mark, "set": picked})
        else:
            real_pending = setup_requests._pending

            def revoke_after_read(req_id, at):
                row = real_pending(req_id, at)
                pc.asked.store.revoke_client_atomic(pc.jkt)
                return row

            with monkeypatch.context() as patch:
                patch.setattr(setup_requests, "_pending", revoke_after_read)
                status, said = await pc.ask("POST", f"/chat-cards/setup-requests/{ident}/decline", json={})

        assert (status, said) == (403, ALLOW)
        assert changed(root, snapshot) == {} and setup_requests.get(ident)["state"] == "pending"
        assert audit.flush() and not list(audit.read(kind=f"routine_request_{'approved' if action == 'approve' else 'declined'}", data_root=root))


async def test_setup_request_answer_keeps_only_what_the_card_reads(tmp_path, monkeypatch):
    """앞뒤 정의의 답이 로컬 보기에서 정확히 말하지 않을 칸만 뺀 것과 같은지 잰다 - 새 칸이 생기면 결정을 내릴 때까지 실패한다."""
    now = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(authoring, "clock", lambda: now)
    origin = {"kind": "agent", "source": "chat_engine", "agent_id": "codex", "thread_id": "thread-1"}
    not_said = {"origin", "consent", "status", "turned_off", "edited", "setup_request_id", "schema", "limits_schema",
                "source", "run", "can_pause_original", "pending_proposals"}

    def expected_from_local(local_view):
        def strip_routine(row):
            if not isinstance(row, dict):
                return row
            out = {k: copy.deepcopy(v) for k, v in row.items() if k not in not_said}
            if isinstance(out.get("trigger"), dict):
                out["trigger"].pop("hook", None)
            if isinstance(out.get("notify"), dict):
                out["notify"].pop("channels", None)
            return out

        return {**local_view, "before": strip_routine(local_view["before"]), "after": strip_routine(local_view["after"])}

    async with two(tmp_path, monkeypatch) as pc:
        root = deepseek_pc(tmp_path / "pc", monkeypatch)
        repo = tmp_path / "SECRET-FOLDER-PATH"
        repo.mkdir()
        subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
        project = projects.add_project(repo, name="Widget Repo")
        projects.update_project(project["project_id"], {"autonomy": {"stage": "N2"}})
        # 팀 루틴(maintain · guards · events · webhook 서명 · 필터 · combine · dedupe_key)을 만든 뒤 Chat 에이전트로 바꾸는 요청과 그대로 켜는 요청 둘 다 잰다.
        atomic_io.write_json(storage.structures_dir() / "crew.json", {
            "meta": {"id": "crew", "name": "Review Crew", "status": "testing"},
            "graph": {"nodes": [{"id": "lead", "kind": "agent", "agent_ref": "claude", "role_prompt": "PRIVATE-TEAM-PROMPT",
                                 "harness_mode": "isolated", "transport": "headless"}], "edges": [], "final_output": "lead"},
            "policy": {"max_total_calls": 10},
        })
        team_doc, errors, _ = authoring.validate({
            "id": "full-routine", "name": "Full routine", "description": "Watches releases.",
            "owner": {"team_id": "crew"}, "mode": "maintain", "project_id": project["project_id"],
            "task": {"template": "Inspect release {{body.tag}}."},
            "notify": {"when": "every_run"}, "network": True,
            "limits": {"daily_runs": 12, "runtime_seconds": 7200, "max_calls": 6},
            "events": {"types": ["ci_failed", "issue_labeled"], "labels": ["bug"], "cooldown_seconds": 600},
            "guards": {"max_open_prs": 5, "quota_reserve_pct": 30, "scout": {"kind": "git_changed"},
                       "backoff_max_failures": 4, "create_draft_pr": False, "allowed_paths": ["src/**"], "max_followups": 3},
            "trigger": {
                "kind": "webhook", "timezone": "UTC",
                "signature": {"header": "x-hub-signature-256", "encoding": "hex", "prefix": "sha256="},
                "filters": [{"path": "body.action", "op": "equals", "value": "opened"},
                            {"path": "body.tag", "op": "in", "values": ["v1", "v2"]},
                            {"path": "body.id", "op": "exists"}],
                "dedupe_key": "{{body.id}}", "combine": {"key": "{{body.repo}}", "seconds": 180},
            },
        }, now=now)
        assert errors == []
        saved_team_routine = authoring.create(team_doc, origin=origin, by="codex", now=now)
        hook_name = saved_team_routine["trigger"]["hook"]
        # 꺼진 까닭과 편집 표지까지 실린 저장본에서 두 요청을 만든다.
        atomic_io.write_json(store.path("definition", "full-routine"), {
            **saved_team_routine, "edited": True, "setup_request_id": "sur_" + "0" * 32,
            "turned_off": {"by": "codex", "reason": "Paused", "at": now.isoformat(), "changed": True},
        })
        claude_model = next(row for row in storage.list_models() if row["id"] == "claude-code")
        chosen_model = claude_model["submodels"][0]
        req_chat = setup_requests.ask_update("full-routine", {
            "agentId": "claude", "runsIn": "chat", "permission": "auto", "conversation": "same", "worktree": True,
            "model": chosen_model, "effort": "high", "projectId": project["project_id"],
            "description": "Runs in Chat.", "notify": "changed", "limits": {"dailyRuns": 20, "runtimeSeconds": 14400},
            "webhook": {"filters": [{"path": "body.action", "op": "equals", "value": "published"}],
                        "dedupeKey": "{{body.delivery}}", "combine": {"key": "{{body.repo}}", "seconds": 240}},
        }, origin=origin, by="codex", turn_on=True, now=now)

        local_screen = await Screen.open(pc.there)
        status, local_chat = await local_screen("GET", f"/api/setup-requests/{req_chat}")
        assert status == 200, local_chat
        status, away_chat = await pc.ask("GET", f"/chat-cards/setup-requests/{req_chat}")
        assert status == 200, away_chat
        assert away_chat["request"] == expected_from_local(local_chat)
        # 채운 칸이 실제로 남아 있는지 빈 검사가 아닌지 확인한다.
        b, a = away_chat["request"]["before"], away_chat["request"]["after"]
        assert b["guards"]["scout"] == {"kind": "git_changed"} and b["guards"]["allowed_paths"] == ["src/**"]
        assert b["events"]["labels"] == ["bug"] and b["mode"] == "maintain" and b["limits"]["max_calls"] == 6
        assert b["trigger"]["signature"]["header"] == "x-hub-signature-256" and len(b["trigger"]["filters"]) == 3
        assert b["trigger"]["combine"] == {"key": "{{body.repo}}", "seconds": 180} and b["trigger"]["dedupe_key"] == "{{body.id}}"
        assert a["chat"] == {"permission": "auto", "conversation": "same", "worktree": True, "model": chosen_model, "effort": "high"}
        assert a["trigger"]["signature"]["header"] == "x-hub-signature-256" and a["trigger"]["combine"]["seconds"] == 240
        assert away_chat["agents"] == [{"id": "claude", "name": roster.get_agent("claude")["name"], "harness_id": "claude", "engine": {"model_id": "claude-code"}}]
        assert away_chat["teams"] == [{"meta": {"id": "crew", "name": "Review Crew"}}]
        assert away_chat["projects"] == [{"project_id": project["project_id"], "name": "Widget Repo"}]
        assert [m["id"] for m in away_chat["models"]] == ["claude-code"]
        said = json.dumps(away_chat)
        for private in (hook_name, "SECRET-FOLDER-PATH", "PRIVATE-TEAM-PROMPT", DEEPSEEK_KEY, DEEPSEEK_KEY[-4:], "@example.test", "base_url", "config_dir", "channels"):
            assert private not in said, private

        # 팀 루틴 자체를 켜는 요청(`after` 에 mode · guards · events · max_calls 가 모두 선다)도 같은 규칙이다.
        req_team = setup_requests.ask_update("full-routine", {}, origin=origin, by="codex", turn_on=True, now=now)
        status, local_team = await local_screen("GET", f"/api/setup-requests/{req_team}")
        assert status == 200, local_team
        status, away_team = await pc.ask("GET", f"/chat-cards/setup-requests/{req_team}")
        assert status == 200 and away_team["request"] == expected_from_local(local_team)
        assert away_team["agents"] == [] and away_team["models"] == []
        assert away_team["teams"] == [{"meta": {"id": "crew", "name": "Review Crew"}}]

        # 지워진 에이전트 · 팀 · 프로젝트는 답의 목록에서 빠지고 오류 없이 읽힌다.
        custom("temp_agent")
        chat_engine.set_switches("temp_agent", {"enabled": True})
        req_deleted = setup_requests.ask_create(
            {"id": "temp-r", "name": "Temp", "agentId": "temp_agent", "task": "Work.", "runsIn": "chat",
             "permission": "ask", "everyMinutes": 60, "timezone": "UTC"},
            origin=origin, by="codex", turn_on=True, now=now)
        roster.delete_agent("temp_agent")
        (storage.structures_dir() / "crew.json").unlink()
        proj_file = projects._registry_path()
        atomic_io.write_json(proj_file, {**json.loads(proj_file.read_text(encoding="utf-8")), "projects": []})
        status, after_delete_team = await pc.ask("GET", f"/chat-cards/setup-requests/{req_team}")
        assert status == 200 and after_delete_team["teams"] == [] and after_delete_team["projects"] == []
        status, after_delete_agent = await pc.ask("GET", f"/chat-cards/setup-requests/{req_deleted}")
        assert status == 200 and after_delete_agent["agents"] == [] and after_delete_agent["models"] == []
