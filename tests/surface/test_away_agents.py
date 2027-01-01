"""본인의 다른 컴퓨터에서 누른 에이전트 카드를 이 컴퓨터가 저장한다(D886).

두 앱 · 릴레이 · 터널은 진짜이고(`_own_world`), 부탁받는 컴퓨터의 로스터와 모델은 `_chat_engine_world` 의 것이다. 카드가 짓고 읽는 꼴은 화면의 코드(`builderDocs.js`)를 node 로 부른다.
누가 이 길을 못 여는지는 표 전체를 도는 `test_connect_own.py` · `test_people_computers.py` 가 재고, 여기서는 저장이 일어나지 않았는지를 잰다. 모델도 CLI 도 뜨지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import threading
from types import SimpleNamespace

import httpx
import pytest

from _builder_docs import WINDOW, builder_docs
from _chat_engine_world import DEEPSEEK_KEY, custom, deepseek_pc, saved_team, world
from _guest_world import Person
from _own_world import connect, files_under, make_app, two
from _paths import REPO_ROOT
from backend import atomic_io, audit, away_agents, away_door, chat_engine, ingress, own_computers, roster, skill_store, storage, studio_tools
from backend.connect_client import _ClientRelayTunnel
from backend.connect_errors import ConnectError
from backend.connect_own import Line, Question
from backend.run_manager import RunHandle

pytestmark = pytest.mark.no_api_auth

SKILL = {"name": "cad_modeling", "title": "CAD modeling", "icon": "box", "description": "Turn a brief into a parametric part.", "whenToUse": "When a part needs a 3D model.",
         "tools": "Fusion", "task": "Model the part.", "procedure": "1. Sketch.\n2. Extrude.", "checks": "- It is fully constrained."}
TOOL = {"id": "part-id", "name": "Part id", "description": "Read the id", "icon": "tag", "operation": "json_pointer", "expression": "/id"}
TEMPLATE = {"id": "part_title", "kind": "tool", "mode": "create", "selected": True, "title": "Part title", "description": "Format part numbers.", "template": "{{number|upper}}"}
DESIGNER = {"id": "cad_designer", "name": "CAD Designer", "description": "Designs parts.", "instructions": "You design BRACKETS-ONLY-IN-THIS-TEST parts.", "access": "edits",
            "delegatable": True, "profileIcon": "compass", "profileColor": "pink", "profileHead": "helmet", "newSkills": [SKILL], "newTools": [TOOL], "items": [TEMPLATE]}
ON_CLAUDE = {"kind": "engine", "base": "claude", "provider": "claude", "model": None, "effort": None}
ON_A_KEY = {"kind": "api", "base": "deepseek-api", "provider": "deepseek", "model": "deepseek-chat-v9"}


@pytest.fixture
def docs(tmp_path):
    return builder_docs(tmp_path)


@pytest.fixture
def window(tmp_path):
    """Agent Hub 의 New agent 창이 고르고 짓는 꼴(`engineAgent.js`)."""
    return builder_docs(tmp_path, WINDOW)


def rows_for_keys() -> None:
    """이 저장소의 API 행들을 그 컴퓨터의 모델 목록에 더한다."""
    path = storage.registry_dir() / "models.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    kept = {row["id"] for row in rows}
    real = json.loads((REPO_ROOT / "registry" / "models.json").read_text(encoding="utf-8"))
    path.write_text(json.dumps([*rows, *(row for row in real if row.get("interface") == "api" and row["id"] not in kept)]), encoding="utf-8")


@pytest.fixture
async def desk(docs, tmp_path, monkeypatch):
    """부탁받는 앱 하나를 승인된 컴퓨터의 이름으로 곧바로 부른다. `docs` 가 먼저다 - `deepseek_pc` 가 PATH 의 node 를 가짜로 바꾼다."""
    deepseek_pc(tmp_path, monkeypatch)
    rows_for_keys()
    app = make_app(tmp_path / "nabla", monkeypatch)
    device = ingress.Device("laptop-key", "dev_laptop", "Laptop", lambda: True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=own_computers._Asked(app, device)), base_url="http://127.0.0.1") as client:
        async def ask(method, path, **kwargs):
            answer = await client.request(method, "/api" + path, **kwargs)
            return answer.status_code, answer.json()

        yield ask


def saved_there(aid: str) -> dict | None:
    return roster.get_agent(aid)


def engine_save(docs, agent=DESIGNER, model=ON_CLAUDE) -> dict:
    return {"kind": "engine", "agent": docs("agentBody", agent, model)}


def api_save(docs, models, agent, model=ON_A_KEY) -> dict:
    return {"kind": "api", "agent": {**docs("apiAgentDoc", agent, model, models), "studio": {"newSkills": [docs("newSkillFields", skill) for skill in agent.get("newSkills", [])],
                                                                                              "instructions": agent["instructions"]}}}


def asked_of(docs, agent=DESIGNER) -> dict:
    """답을 놓친 화면이 견주어 달라고 보내는 것 - 카드의 계획에 든 글이다."""
    return {"id": agent["id"], **docs("plannedTexts", agent)}


def told(found: dict, agent: dict) -> tuple:
    """화면이 하는 대로 채운 (행, 에이전트, 지시문) - 글은 같다고 들은 것만 계획의 것이다(`awayBuilder.js` 의 `savedThere`)."""
    named = {key: agent[key] for key in ("name", "description")} if found["same"]["agent"] else {}
    return found["row"] and {**found["row"], **named}, {**found["agent"], **named}, agent["instructions"] if named else ""


# ── 끝에서 끝까지 ─────────────────────────────────────────────────────────────────────
async def test_the_hub_only_shows_the_cards_of_the_computer_asked(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        world(tmp_path, monkeypatch)
        custom("reviewer", name="Reviewer", description="Reviews changes", soul="Private instructions")
        chat_engine.write_setting("reviewer", enabled=True)
        custom("writer", name="Writer <hidden@example.test>", description="Files in /home/private/work", enabled=False)
        custom("both", name="디자인 / 리뷰", description="Takes 10 ~ 20 minutes, see https://example.test/a")
        saved_team("review", "Review team", lead="reviewer")
        teams = storage.structures_dir()
        atomic_io.write_json(teams / "pair.json", {"meta": {"id": "pair", "name": "Pair @ night"}, "graph": {"edges": [], "nodes": [
            {"id": "one", "kind": "agent", "agent_ref": "writer"}, {"id": "two", "kind": "agent", "agent_ref": "reviewer", "dispatch": True}]}})
        # 손으로 고친 팀 둘 - 하나는 그래프가, 하나는 노드의 칸이 읽을 수 없는 꼴이다
        atomic_io.write_json(teams / "bent.json", {"meta": {"id": "bent", "name": "Bent"}, "graph": {"nodes": "gone"}})
        atomic_io.write_json(teams / "odd.json", {"meta": {"id": "odd", "name": "Odd"}, "graph": {"nodes": [{"id": "a", "kind": "agent", "agent_ref": ["x"], "role": "Lead"}], "edges": []}})

        status, hub = await pc.ask("GET", "/agent-hub")
        assert status == 200, hub
        assert set(hub) == {"agents", "teams"}
        cards = {row["id"]: row for row in hub["agents"]}
        assert cards.keys() >= {"reviewer", "writer"} and "claude" not in cards
        for card in cards.values():
            assert set(card) == {"id", "name", "description", "picture", "harness_id", "model", "effort", "enabled", "inChat", "status", "busy", "waiting"}
        assert cards["reviewer"]["inChat"] and cards["reviewer"]["description"] == "Reviews changes"
        assert cards["reviewer"]["model"] and cards["reviewer"]["harness_id"]
        assert cards["reviewer"]["picture"] and not cards["writer"]["inChat"] and not cards["writer"]["enabled"]
        assert (cards["writer"]["name"], cards["writer"]["description"]) == ("Writer", "Files in")
        assert (cards["both"]["name"], cards["both"]["description"]) == ("디자인 / 리뷰", "Takes 10 ~ 20 minutes, see")
        shown = {team["name"]: team["members"] for team in hub["teams"]}
        assert shown["Review team"] == [{"agent": "reviewer"}]
        assert shown["Pair @ night"] == [{"agent": "reviewer"}, {"agent": "writer"}]
        assert (shown["Bent"], shown["Odd"]) == ([], [])
        for private in ("Private instructions", "hidden@", "private/work", "example.test", "api_key_env", "homePath", "role_prompt"):
            assert private not in json.dumps(hub)
        for other in ("/opt/private", "~/work/notes.md", r"C:\Users\Kim Lee\plans", r"\\server\share", "KEY_NAME_API_KEY", "name&#64;example.test", {"prompt": "secret"},
                      "SHOP_API_KEY=" + "a1B2" * 4, "Uses token: " + "a1B2" * 4 + " for the shop"):
            assert not away_agents._hub_text(other)
        for told, seen in (("Reads (/home/kim/plans) daily", "Reads daily"), ("Fills (/opt/demo/forms)", "Fills"), ("Saves to:/opt/demo/forms", "Saves"),
                           (r"Opens (D:\work\a b)", "Opens"), ("Uses SAMPLE_SERVICE_CREDENTIAL", "Uses"), ("Wri\u200bter", "Writer")):
            assert away_agents._hub_text(told) == seen
        for fine in ("R&D / QA", "@reviewer", "and/or", "1:1 notes", "/review helper"):
            assert away_agents._hub_text(fine) == fine


async def test_hub_sends_only_card_facts_and_follows_active_runs(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        world(tmp_path, monkeypatch)
        offline = {"state": "offline"}
        facts = {
            "reviewer": {"installed": True, "logged_in": False, "readiness": offline},
            "writer": {"key": "missing", "readiness": offline},
            "maker": {"logged_in": False, "snapshot": {"auth": {"source": "harness_key"}}, "readiness": offline},
            "copy": {"duplicate_of": True, "readiness": offline},
            "ended": {"readiness": {"state": "offline", "reason_code": "model_ended"}},
            "odd": {},
        }
        for aid in facts:
            custom(aid)

        def cached(doc, *, cached_only=False, opened=False):
            assert cached_only is False and opened is False
            status = facts[doc["id"]]
            return {"email": "private@example.test", "org": "Private label", "key_name": "PRIVATE_SERVICE_KEY",
                    "path": "/private/path", "last_probe": {"error": "private failure"}, "installed": 1, "logged_in": "private value",
                    "key": "private key", **status, "duplicate_of": "other-account-id" if status.get("duplicate_of") else None,
                    "readiness": {"state": "private state", "reason_code": "private code", "reason": "private reason", **status.get("readiness", {})},
                    "snapshot": {"auth": {"source": "private source", "label": "Private label", **status.get("snapshot", {}).get("auth", {})}}}

        monkeypatch.setattr(away_agents.roster_api, "_bulk_status_one", cached)
        handle = RunHandle("private-run")
        pc.there.state.manager.handles[handle.run_id] = handle
        handle.runner = SimpleNamespace(
            structure={"meta": {"name": "Private title"}, "graph": {"nodes": [{"id": "private-node", "agent_ref": "reviewer"}]}},
            query="Private task", node_states={"a": {"state": "waiting", "agent_id": "writer", "reason": "Private question"},
                                               "b": {"state": "running", "agent_id": "maker"}})
        handle.append_event({"event": "node_start", "node": "private-node#1"})
        status, hub = await pc.ask("GET", "/agent-hub")
        assert status == 200
        cards = {row["id"]: row for row in hub["agents"]}
        assert {aid: cards[aid]["status"] for aid in facts} == facts
        assert {aid for aid, card in cards.items() if card["busy"]} == {"reviewer", "maker"}
        assert {aid for aid, card in cards.items() if card["waiting"]} == {"writer"}
        for private in ("private", "other-account-id", "example.test", "service_key", "last_probe", "key_name"):
            assert private not in json.dumps(hub).lower()
        handle.done.set()
        status, hub = await pc.ask("GET", "/agent-hub")
        assert status == 200 and all(row["busy"] is False and row["waiting"] is False for row in hub["agents"])


async def test_hub_does_not_wait_for_a_sign_in_or_lose_other_cards(tmp_path, monkeypatch):
    async with two(tmp_path, monkeypatch) as pc:
        world(tmp_path, monkeypatch)
        custom("slow", runtime="openai_compat", model_id="", engine={"base_url": "https://api.example.test/v1", "model": "sample", "submodel": "sample"})
        for aid in ("failed", "checking", "known"):
            custom(aid)
        cancelled = asyncio.Event()

        async def slow_http(doc, *, check_local_model=True):
            assert doc["id"] == "slow" and check_local_model is False
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        def cached_cli(doc, *, cached_only=False, opened=False):
            if doc["id"] == "failed":
                raise RuntimeError("private failure")
            return {"checking": doc["id"] == "checking", "logged_in": False, "readiness": {"state": "offline"}}

        monkeypatch.setattr(away_agents.roster_api, "screen_status_async", slow_http)
        monkeypatch.setattr(away_agents.roster_api, "_bulk_status_one", cached_cli)
        status, hub = await asyncio.wait_for(pc.ask("GET", "/agent-hub"), timeout=3)
        assert status == 200 and cancelled.is_set()
        cards = {row["id"]: row for row in hub["agents"]}
        for aid in ("slow", "failed", "checking"):
            assert cards[aid]["status"] == {} and cards[aid]["model"]
        assert cards["known"]["status"] == {"logged_in": False, "readiness": {"state": "offline"}}
        assert "private failure" not in json.dumps(hub)


async def test_hub_reads_live_runs_without_recovering_orphans(tmp_path, monkeypatch):
    from backend import procinfo, run_recovery, runs_api

    async with two(tmp_path, monkeypatch) as pc:
        world(tmp_path, monkeypatch)
        custom("reviewer")
        day = storage.runs_dir() / "2026-12-29"
        for rid, pid in (("live", 1), ("gone", 2)):
            folder = day / f"run_{rid}"
            folder.mkdir(parents=True)
            atomic_io.write_json(folder / "live.json", {"run_id": rid, "pid": pid, "busy_agents": ["reviewer"]})
        broken = day / "run_broken"
        broken.mkdir()
        atomic_io.write_text(broken / "live.json", "{")
        recovered = []
        monkeypatch.setattr(procinfo, "alive", lambda pid, *_: pid == 1)
        monkeypatch.setattr(run_recovery, "recover", lambda folder: recovered.append(folder.name))

        status, hub = await pc.ask("GET", "/agent-hub")
        assert status == 200 and next(row for row in hub["agents"] if row["id"] == "reviewer")["busy"]
        assert recovered == []
        here = await runs_api.active_runs(pc.there.state.manager)
        assert [run["run_id"] for run in here] == ["live"]
        assert sorted(recovered) == ["run_broken", "run_gone"]


async def test_hub_leaves_local_model_checks_to_this_computer(desk, monkeypatch):
    from backend import local_models, roster_api

    calls = []

    def models(url, **kwargs):
        calls.append(url)
        return True, [], None

    monkeypatch.setattr(local_models, "list_models_for_endpoint", models)
    url = "http://127.0.0.1:43127/v1"
    doc = custom("local_review", runtime="openai_compat", model_id="", engine={"base_url": url, "model": "sample", "submodel": "sample"})
    for _ in range(2):
        status, hub = await desk("GET", "/agent-hub")
        assert status == 200
        card = next(row for row in hub["agents"] if row["id"] == doc["id"])
        assert not calls
        assert card["status"] == {}
    here = await roster_api.screen_status_async(doc)
    assert calls == [url] and here["readiness"]["reason_code"] == "model_unavailable"


async def test_hub_gives_the_screen_lane_more_time_than_one_http_check(desk, monkeypatch):
    import time

    # 한 줄로 읽는 40편의 묶음은 느린 HTTP 한 편의 기한(`_HUB_IO_TIMEOUT`)보다 오래 걸려도 끝까지 읽는다.
    docs = {f"worker{i}": {"id": f"worker{i}", "runtime": "cli"} for i in range(40)}
    docs["http"] = {"id": "http", "runtime": "openai_compat"}
    monkeypatch.setattr(away_agents, "_hub_cards", lambda: ({"agents": [{"id": aid} for aid in docs], "teams": []}, docs))
    http_finished = asyncio.Event()

    def cli_status(doc, *, cached_only=False, opened=False):
        if doc["id"] == "worker1":
            time.sleep(away_agents._HUB_IO_TIMEOUT + 0.1)
        return {"logged_in": False, "readiness": {"state": "offline"}}

    async def http_status(doc, *, check_local_model=True):
        assert doc["runtime"] == "openai_compat" and check_local_model is False
        try:
            await asyncio.Event().wait()
        finally:
            http_finished.set()

    monkeypatch.setattr(away_agents.roster_api, "_bulk_status_one", cli_status)
    monkeypatch.setattr(away_agents.roster_api, "screen_status_async", http_status)
    status, hub = await asyncio.wait_for(desk("GET", "/agent-hub"), timeout=3)
    assert status == 200 and http_finished.is_set()
    cards = {row["id"]: row["status"] for row in hub["agents"]}
    assert cards.pop("http") == {}
    assert len(cards) == 40
    assert all(row == {"logged_in": False, "readiness": {"state": "offline"}} for row in cards.values())


def test_the_hub_leaves_out_the_pictures_that_do_not_fit(tmp_path, monkeypatch):
    world(tmp_path, monkeypatch)
    for name in ("first", "second", "third"):
        custom(name)
    face = {"icon": "pen", "color": "blue", "head": "helmet"}
    monkeypatch.setattr(away_agents.agent_pictures, "face", lambda doc: {"image": "data:image/png;base64," + "A" * 2000} if doc["id"] != "third" else dict(face))
    monkeypatch.setattr(away_agents.connect_own, "ANSWER_MAX", 4000)
    hub, _ = away_agents._hub_cards()
    shown = {row["id"]: row["picture"] for row in hub["agents"]}
    assert len(shown["first"]["image"]) > 2000 and shown["second"] is None and shown["third"] == face


async def test_the_hub_checks_remote_access_again_after_reading(tmp_path, monkeypatch):
    app = make_app(tmp_path / "nabla", monkeypatch)
    approved = True

    def read_then_revoke():
        nonlocal approved
        approved = False
        return {"agents": [{"id": "private", "name": "Private name"}], "teams": []}, {}

    monkeypatch.setattr(away_agents, "_hub_cards", read_then_revoke)
    device = ingress.Device("laptop-key", "dev_laptop", "Laptop", lambda: approved)
    transport = httpx.ASGITransport(app=own_computers._Asked(app, device))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        answer = await client.get("/api/agent-hub")
        assert not approved and answer.status_code == 403 and "Private name" not in answer.text


async def test_an_agent_pressed_on_the_laptop_is_made_on_the_desk_pc(tmp_path, monkeypatch, docs):
    async with two(tmp_path, monkeypatch) as pc:
        root = world(tmp_path, monkeypatch)
        status, offered = await pc.ask("GET", "/new-agents")
        assert status == 200, offered
        bases = docs("builderBases", {**offered, "roster": offered["bases"], "engineAgents": [], "apiKeys": offered["keys"]})
        assert {"claude", "claude-work", "codex", "agy"} <= {base["id"] for base in bases}

        body = engine_save(docs)
        status, made = await pc.ask("POST", "/new-agents", json=body)
        assert (status, made["agentId"], made["enabled"], made["refusal"]) == (201, "cad_designer", True, None)
        assert saved_there("cad_designer")["name"] == "CAD Designer" and skill_store.load("cad_modeling")
        assert chat_engine.read_settings()["cad_designer"] == {"enabled": True, "ceiling": "edits", "base_agent": "claude"}

        # 답을 잃은 화면이 다시 보내도, 같은 부탁이 되풀이되어도 하나다 - 화면은 이미 있는 것이 제 것인지 읽어 본다
        status, said = await pc.ask("POST", "/new-agents", json=body)
        assert (status, said["error"]["code"]) == (409, "conflict") and "code" not in said
        status, found = await pc.ask("POST", "/new-agents/check", json=asked_of(docs))
        assert status == 200 and docs("sameEngineAgent", *told(found, DESIGNER), body["agent"])
        assert [row["id"] for row in roster.list_agents()].count("cad_designer") == 1

        # 어느 컴퓨터에서 눌렀는지 그 컴퓨터의 기록에 한 번 남는다. 지시문은 릴레이에도, 보는 컴퓨터에도 없다
        assert audit.flush()
        line, = audit.read(kind="agent_created", data_root=root)
        assert (line["actor"], line["agent"]) == ({"type": "device", "id": "Laptop"}, "cad_designer") and "BRACKETS" not in json.dumps(line)
        assert b"BRACKETS-ONLY" not in files_under(tmp_path / "here", tmp_path / "here-connect", tmp_path / "relay")


# ── 저장이 일어나지 않는 자리 ───────────────────────────────────────────────────────────
async def test_a_computer_that_lost_its_approval_saves_nothing(tmp_path, monkeypatch, docs):
    async with two(tmp_path, monkeypatch, connected=False) as pc:
        world(tmp_path, monkeypatch)
        before = {row["id"] for row in roster.list_agents()}
        body, check = engine_save(docs), asked_of(docs)

        async def refused(code):
            for method, path, sent in (("GET", "/agent-hub", {}), ("GET", "/agent-hub/agents/reviewer", {}), ("GET", "/new-agents", {}), ("POST", "/new-agents", {"json": body}), ("POST", "/new-agents/check", {"json": check}),
                                       ("GET", "/new-agents/programs?id=use_blender", {})):
                status, said = await pc.ask(method, path, **sent)
                assert (status in (403, 409), said["code"]) == (True, code), (method, path, said)
            assert {row["id"] for row in roster.list_agents()} == before

        await refused("not_connected")
        await connect(pc.asking, pc.asked, role="peer")                          # 에이전트에게 맡기기만 승인한 컴퓨터다
        await refused("remote_access_needed")
        await connect(pc.asking, pc.asked)
        assert (await pc.ask("GET", "/new-agents"))[0] == 200
        proxy = pc.asking._proxies[pc.device]
        stranger = pc.relay.token(Person("ana@example.test", "Ana Lee"))         # 다른 계정이 같은 기기 열쇠를 들고 왔다
        tunnel = _ClientRelayTunnel(relay_url=pc.relay.url, host_device_id=pc.device, host_public_key_ed25519=proxy.host_public_key_ed25519, store=pc.asking.store,
                                    get_access_token=lambda: _value(stranger))
        with pytest.raises(ConnectError):
            await Line(lambda: tunnel).ask(Question("POST", "/api/new-agents"), json.dumps(body).encode())
        with pytest.raises(ConnectError):
            await Line(lambda: tunnel).ask(Question("GET", "/api/agent-hub"))
        await pc.asked.revoke_client(pc.jkt)
        await refused("client_not_approved")
        await pc.asking.logout()
        await refused("not_connected")


async def test_change_card_works_from_an_approved_computer_and_stays_closed_to_others(tmp_path, monkeypatch):
    from _chat_engine_world import custom
    from backend import capability_suggestions, chat_engines, repository_edit

    async with two(tmp_path, monkeypatch) as pc:
        root = world(tmp_path, monkeypatch)
        custom("writer", soul="You review diffs. See https://example.test/old.")
        custom("retired")
        custom("editor", soul="Original instructions.")
        custom("keeper", soul="Keep this.")
        custom("guarded", soul="Do not touch.")
        path = "/chat-cards/capability"
        plan = {"type": "agent_changes", "threadId": "t", "messageId": "m", "action": "preview",
                "proposedAt": "2099-01-01T00:00:00Z", "changes": [
                    {"id": "writer", "action": "edit", "instructions": "Write news. See https://example.test/new."},
                    {"id": "retired", "action": "remove"}]}
        local = capability_suggestions.decide(plan)
        approved = {**plan, "action": "accept", "versions": {r["id"]: r["version"] for r in local["rows"]}}
        assert set(approved["versions"]) == {"writer", "retired"}

        # 다른 계정은 같은 기기 열쇠를 들고 와도 거절되고 아무것도 바뀌지 않는다.
        proxy = pc.asking._proxies[pc.device]
        stranger = pc.relay.token(Person("ana@example.test", "Ana Lee"))
        tunnel = _ClientRelayTunnel(relay_url=pc.relay.url, host_device_id=pc.device, host_public_key_ed25519=proxy.host_public_key_ed25519,
                                    store=pc.asking.store, get_access_token=lambda: _value(stranger))
        with pytest.raises(ConnectError):
            await Line(lambda: tunnel).ask(Question("POST", "/api" + path), json.dumps(approved).encode())
        assert roster.get_agent("retired") and roster.get_agent("writer")["name"] == "Writer"
        assert (storage.registry_dir() / "souls/writer.md").read_text(encoding="utf-8").startswith("You review diffs. See https://example.test/old.")
        assert (storage.registry_dir() / "souls/retired.md").exists()

        # 승인된 컴퓨터의 미리 보기는 앞뒤 글을 그대로 돌려준다(`sayable` 이 웹 주소를 자르지 않는다).
        status, preview = await pc.ask("POST", path, json=plan)
        assert status == 200 and preview == local
        by_id = {row["id"]: row for row in preview["rows"]}
        assert by_id["writer"]["diff"]["instructions"] == [
            "You review diffs. See https://example.test/old.",
            "Write news. See https://example.test/new.",
        ]
        assert by_id["retired"]["status"] == "ready" and by_id["retired"]["removesInstructions"] is True

        # 승인하면 이 컴퓨터에 저장 · 삭제하고 엔진에 알리며, 다시 눌러도 같은 영수증이다.
        told = []
        monkeypatch.setattr(chat_engines, "tell_engine", lambda: told.append(1))
        status, done = await pc.ask("POST", path, json=approved)
        assert (status, done["status"], len(told)) == (200, "applied", 1)
        assert {row["id"]: row["status"] for row in done["rows"]} == {"writer": "saved", "retired": "removed"}
        assert (storage.registry_dir() / "souls/writer.md").read_text(encoding="utf-8").strip() == "Write news. See https://example.test/new."
        assert roster.get_agent("retired") is None and not (storage.registry_dir() / "souls/retired.md").exists()
        assert await pc.ask("POST", path, json=approved) == (200, done)

        # 감사 줄에는 기기가 남고 `capability_applied` 는 덧붙이지 않는다.
        assert audit.flush()
        edited = [line for line in audit.read(kind="agent_edited", data_root=root) if line["actor"] == {"type": "device", "id": "Laptop"}]
        removed = [line for line in audit.read(kind="agent_removed", data_root=root) if line["actor"] == {"type": "device", "id": "Laptop"}]
        assert [line["agent"] for line in edited] == ["writer"] and [line["agent"] for line in removed] == ["retired"]
        assert list(audit.read(kind="capability_applied", data_root=root)) == []

        # 그사이 바뀐 에이전트는 stale 이고 아무것도 저장하지 않는다.
        stale_plan = {"type": "agent_changes", "threadId": "t", "messageId": "m-stale", "action": "preview",
                      "proposedAt": "2099-01-01T00:00:00Z", "changes": [{"id": "editor", "action": "edit", "instructions": "New text."}]}
        status, stale_preview = await pc.ask("POST", path, json=stale_plan)
        assert status == 200 and stale_preview["status"] == "preview"
        current_editor = roster.get_agent("editor")
        roster.save_agent({**current_editor, "description": "Changed in between"})
        status, stale_done = await pc.ask("POST", path, json={
            **stale_plan, "action": "accept", "versions": {"editor": stale_preview["rows"][0]["version"]}})
        assert status == 200 and stale_done["status"] == "failed" and stale_done["rows"][0]["status"] == "stale"
        assert (storage.registry_dir() / "souls/editor.md").read_text(encoding="utf-8").strip() == "Original instructions."
        assert roster.get_agent("editor")["description"] == "Changed in between"

        # Dismiss 는 영수증만 남기고 에이전트는 건드리지 않는다.
        dismiss_plan = {"type": "agent_changes", "threadId": "t", "messageId": "m-dismiss", "action": "preview",
                        "proposedAt": "2099-01-01T00:00:00Z", "changes": [{"id": "keeper", "action": "remove"}]}
        status, dismissed = await pc.ask("POST", path, json={**dismiss_plan, "action": "dismiss"})
        assert status == 200 and dismissed == {"status": "dismissed", "rows": []}
        assert await pc.ask("POST", path, json={**dismiss_plan, "action": "accept", "versions": {"keeper": "v"}}) == (200, dismissed)
        assert roster.get_agent("keeper") is not None
        status, conflict = await pc.ask("POST", path, json={
            **dismiss_plan, "changes": [{"id": "editor", "action": "remove"}], "action": "dismiss"})
        assert status == 409 and conflict["error"]["code"] == "conflict"

        # 읽기와 쓰기 사이에 승인이 거두어지면 어떤 파일도 바뀌지 않는다.
        guard_plan = {"type": "agent_changes", "threadId": "t", "messageId": "m-guard", "action": "preview",
                      "proposedAt": "2099-01-01T00:00:00Z", "changes": [{"id": "guarded", "action": "remove"}]}
        status, guard_preview = await pc.ask("POST", path, json=guard_plan)
        assert status == 200 and guard_preview["status"] == "preview"
        snapshot = {p.relative_to(root).as_posix(): p.read_bytes() for name in ("registry", "structures", "config")
                    for p in sorted((root / name).rglob("*")) if p.is_file() and p.suffix != ".lock"}
        real_tx = repository_edit.transaction

        class RevokeOnLock:
            def __enter__(self):
                self._ctx = real_tx()
                self._ctx.__enter__()
                pc.asked.store.revoke_client_atomic(pc.jkt)
                return self

            def __exit__(self, *exc):
                return self._ctx.__exit__(*exc)

        with monkeypatch.context() as patch:
            patch.setattr(repository_edit, "transaction", RevokeOnLock)
            status, refused = await pc.ask("POST", path, json={
                **guard_plan, "action": "accept", "versions": {"guarded": guard_preview["rows"][0]["version"]}})
        assert status == 403 and refused == {"detail": "Allow Remote access for this computer there first"}
        after = {p.relative_to(root).as_posix(): p.read_bytes() for name in ("registry", "structures", "config")
                 for p in sorted((root / name).rglob("*")) if p.is_file() and p.suffix != ".lock"}
        assert after == snapshot and roster.get_agent("guarded") is not None


async def _value(value):
    return value


async def test_the_new_agent_window_finds_again_what_it_made(docs, window, desk):
    """창에서 이 컴퓨터를 고르면(D886 결정 12) 보인 바탕마다 만들어지고, 답을 놓친 창이 물으면 보낸 그것이라고 안다. 한 칸이라도 다르면 그것이 아니다."""
    _, offered = await desk("GET", "/new-agents")
    bases = window("baseAgentChoices", offered["bases"], [], offered["statuses"])
    assert {"claude", "codex", "agy", "deepseek"} <= {base["id"] for base in bases}
    alone = {base["id"] for base in bases if window("personOnly", offered["connectable"], base["harness_id"])}
    assert alone == {"deepseek"}
    for base in bases:
        entry, names = window("modelChoicesFor", offered["models"], base).values()
        ceilings = [row["value"] for row in window("ceilingsOn", base["harness_id"])]
        for number, (name, ceiling, effort) in enumerate((("", ceilings[0], ""), (names[-1] if names else "", ceilings[-1], "high" if base["id"] == "claude" else ""))):
            filled = {"name": f"{base['name']} {number}", "description": "Writes notes.", "soul": "You write notes.", "baseAgent": base["id"], "effort": effort,
                      "model": window("chatModelId", entry, name) if name else "", "delegatable": base["id"] not in alone, "face": {"icon": "pen", "color": "pink", "head": "helmet"}}
            body, other = ({"id": f"made_{base['id'].replace('-', '_')}_{number}", **window("specializedBody", {**filled, "ceiling": to})} for to in (ceiling, ceilings[1]))
            status, said = await desk("POST", "/new-agents", json={"kind": "engine", "agent": body})
            assert (status, said.get("agentId")) == (201, body["id"]), (body, said)
            status, found = await desk("POST", "/new-agents/check", json=asked_of(docs, body))
            assert status == 200 and [docs("sameEngineAgent", *told(found, body), sent) for sent in (body, other)] == [True, False], (body, found)


async def test_an_older_app_there_hears_nothing_about_the_agent(tmp_path, monkeypatch, docs):
    """로그인만 받는 앞 판이다 - 내용을 보내기 전에 안다."""
    async with two(tmp_path, monkeypatch) as pc:
        world(tmp_path, monkeypatch)
        heard = []

        class Before(own_computers.Door):
            def opens(self):
                return ["provider-accounts", "provider-sign-ins"]

            async def call(self, device, question, body):
                heard.append(question)
                return await super().call(device, question, body)

        pc.asked.host_runner.own = Before(pc.there)
        status, said = await pc.ask("GET", "/agent-hub")
        assert (status, said["code"], heard) == (409, "update_needed", [])
        status, said = await pc.ask("POST", "/new-agents", json=engine_save(docs))
        assert (status, said["code"], heard) == (409, "update_needed", []) and saved_there("cad_designer") is None


async def test_a_save_that_was_cut_off_is_finished_before_it_is_looked_for(tmp_path, monkeypatch, docs):
    """저장하는 중에 끊긴 화면은 곧바로 확인한다. 그 확인은 저장이 끝난 뒤의 것을 듣는다 - 만들어진 것을 못 만들었다고 하지 않는다."""
    async with two(tmp_path, monkeypatch) as pc:
        world(tmp_path, monkeypatch)
        body, check, save = engine_save(docs), asked_of(docs), chat_engine.save_new_agent
        begun, finish = threading.Event(), threading.Event()

        def slow(*args, **kwargs):
            begun.set()
            assert finish.wait(20)
            return save(*args, **kwargs)

        monkeypatch.setattr(chat_engine, "save_new_agent", slow)
        saving = asyncio.create_task(pc.ask("POST", "/new-agents", json=body))
        assert await asyncio.to_thread(begun.wait, 20)
        await pc.asked.host_runner.revoke_client_sessions(pc.jkt)
        status, said = await saving
        assert (status, said["code"], saved_there("cad_designer")) == (502, "connection_lost", None)
        looking = asyncio.create_task(pc.ask("POST", "/new-agents/check", json=check))
        assert not (await asyncio.wait({looking}, timeout=0.5))[0]
        finish.set()
        status, found = await looking
        assert status == 200 and docs("sameEngineAgent", *told(found, DESIGNER), body["agent"])


async def test_an_approval_taken_back_while_saving_leaves_nothing(tmp_path, monkeypatch, docs):
    async with two(tmp_path, monkeypatch) as pc:
        root = world(tmp_path, monkeypatch)
        body, before = engine_save(docs), {row["id"] for row in roster.list_agents()}
        monkeypatch.setattr(studio_tools, "prove_new", lambda _tools: pc.asked.store.revoke_client_atomic(pc.jkt))
        assert await pc.ask("POST", "/new-agents", json=body) == (403, {"detail": "Allow Remote access for this computer there first"})
        assert {row["id"] for row in roster.list_agents()} == before and skill_store.load("cad_modeling") is None and studio_tools.for_agent("cad_designer") == []
        assert b"BRACKETS-ONLY" not in files_under(root) and "cad_designer" not in chat_engine.read_settings()
        assert audit.flush() and not audit.read(kind="agent_created", data_root=root)


async def test_only_a_new_agent_with_an_id_is_taken(desk, docs, monkeypatch):
    """있는 에이전트를 고치지 못하고, 카드가 쓰지 않는 칸을 받지 않는다."""
    body, check, proved = engine_save(docs), asked_of(docs), []
    for odd in ({}, body["agent"], {"kind": "engine"}, {**body, "kind": "base"}, {**body, "enabled": True}, {**body, "agent": [body["agent"]]},
                {**body, "agent": {key: value for key, value in body["agent"].items() if key != "id"}}, {**body, "agent": {**body["agent"], "enabled": False}},
                {**body, "agent": {**body["agent"], "localModel": "ollama:any"}}, {**body, "agent": {**body["agent"], "baseAgent": "nobody"}}):
        assert (await desk("POST", "/new-agents", json=odd))[0] == 400, odd
    assert saved_there("cad_designer") is None
    for odd in ({}, {"id": "cad_designer"}, {**check, "more": {}}, {**check, "id": 1}, {**check, "skills": []}, {**check, "tools": None}):
        assert await desk("POST", "/new-agents/check", json=odd) == (400, {"detail": "Send id, agent, skills and tools"}), odd
    held = {aid: saved_there(aid) for aid in ("claude", "codex")}
    monkeypatch.setattr(studio_tools, "prove_new", proved.append)
    for aid in held:
        status, said = await desk("POST", "/new-agents", json={**body, "agent": {**body["agent"], "id": aid}})
        assert (status, proved) == (409, []), said                                  # 이미 있는 이름으로는 카드에 실린 도구의 시험도 돌지 않는다
        # 기본 에이전트는 카드의 것일 수 없다 - 있다는 것 말고는 아무것도 읽히지 않는다
        assert await desk("POST", "/new-agents/check", json={**check, "id": aid}) == (404, {"detail": "Agent not found"})
    assert held == {aid: saved_there(aid) for aid in held}


# ── 그 컴퓨터의 것 그대로 ───────────────────────────────────────────────────────────────
async def test_the_choices_are_the_ones_the_card_shows_on_that_computer(desk, docs):
    """추려 보낸 재료로 지은 목록이 그 컴퓨터 앞의 화면이 짓는 목록과 같다."""
    from backend import api_keys

    status, offered = await desk("GET", "/new-agents")
    assert status == 200
    listed = chat_engine.owner_listing()
    ids = [row["id"] for row in offered["bases"]]
    here = {"roster": [roster.with_harness(doc) for doc in roster.list_agents()], "models": storage.list_models(), "engineAgents": listed["agents"],
            "installed": listed["installed"], "connectable": listed["connectable"], "apiKeys": api_keys.list_keys(),
            "statuses": {aid: {"installed": True, **offered["statuses"][aid]} for aid in ids}}
    there = {**offered, "roster": offered["bases"], "engineAgents": [], "apiKeys": offered["keys"]}
    assert docs("builderBases", json.loads(json.dumps(there))) == docs("builderBases", json.loads(json.dumps(here)))
    bases = docs("builderBases", there)
    assert {base["provider"] for base in bases if base["kind"] == "api"} >= {"deepseek", "openai", "anthropic"} and {"claude", "deepseek"} <= {base["id"] for base in bases}


async def test_no_path_key_or_account_goes_with_the_choices(desk, tmp_path, docs):
    assert (await desk("POST", "/new-agents", json=engine_save(docs)))[0] == 201
    answers = [await desk("GET", "/new-agents"), await desk("POST", "/new-agents/check", json=asked_of(docs)), await desk("GET", "/new-agents/programs?id=use_blender&id=nothing")]
    assert [status for status, _ in answers] == [200, 200, 200]
    said = json.dumps([body for _, body in answers])
    assert DEEPSEEK_KEY not in said and DEEPSEEK_KEY[-4:] not in said                # 가린 꼬리도 없다
    for private in (tmp_path.name, "@example.test", "http://", "https://", "base_url", "config_dir", "command", "args", ".env\""):
        assert private not in said, private
    assert set(answers[0][1]) == {"bases", "models", "installed", "connectable", "keys", "faces", "statuses"}
    assert all(set(state) <= {"installed", "logged_in"} for state in answers[0][1]["statuses"].values())
    assert answers[0][1]["faces"]["cad_designer"] == {"icon": "compass", "color": "pink", "head": "helmet"}


async def test_what_a_person_wrote_by_hand_in_a_model_row_stays_there(desk, docs):
    """모델 행은 사람이 고칠 수 있다 - 파일의 자리와 키의 자리에 붙여 넣은 값은 말하지 않고, 그 행으로 만든 에이전트에도 적지 않는다."""
    path, pasted = storage.registry_dir() / "models.json", "sk-" + "a1B2c3D4" * 5
    rows = json.loads(path.read_text(encoding="utf-8"))
    real = next(row for row in rows if row["id"] == "deepseek-api")
    names = ["good-model", r"C:\Users\someone\models\big.gguf", "/srv/models/big.gguf", "~/big.gguf"]
    mine = {**real, "id": "my-own-api", "submodels": names, "submodel_labels": {name: name for name in names},
            "api": {**real["api"], "base_url": "http://10.0.0.4:8000/v1", "api_key_env": pasted, "model": "good-model"}}
    path.write_text(json.dumps([*rows, mine]), encoding="utf-8")
    _, offered = await desk("GET", "/new-agents")
    row = next(row for row in offered["models"] if row["id"] == "my-own-api")
    assert (row["submodels"], row["submodel_labels"], row["api"]["api_key_env"]) == (["good-model"], {"good-model": "good-model"}, None)
    said = json.dumps(offered)
    assert not any(private in said for private in (pasted, "someone", "big.gguf", "10.0.0.4"))
    agent = api_save(docs, offered["models"], {**DESIGNER, "newTools": [], "items": []})["agent"]
    agent["engine"] = {**agent["engine"], "model_id": "my-own-api", "model": "good-model"}
    assert (await desk("POST", "/new-agents", json={"kind": "api", "agent": agent}))[0] == 201
    assert not saved_there("cad_designer").get("auth") and pasted not in json.dumps(saved_there("cad_designer"))


async def test_what_is_read_back_tells_whose_agent_it_is(desk, docs):
    """`matchesAgent` 가 견주는 것이 모두 온다 - 새 스킬 · 새 도구 · 글틀까지. 글은 같은지만 온다."""
    body, check = engine_save(docs), asked_of(docs)
    planned = body["agent"]
    assert (await desk("POST", "/new-agents", json=body))[0] == 201
    status, found = await desk("POST", "/new-agents/check", json=check)
    assert status == 200 and docs("sameEngineAgent", *told(found, DESIGNER), planned)
    assert found["same"] == {"agent": True, "skills": {"cad_modeling": True, "studio_tool_part_title": True}, "tools": {"part-id": True}}
    assert (found["agent"]["studioToolIds"], found["agent"]["harness"]["skills"]) == (["part_title"], ["cad_modeling.md"])

    # 하나라도 다르면 다르다고 듣는다
    for part, change in (("agent", {"instructions": "You print parts."}), ("agent", {"name": "Another"}), ("skills", {"cad_modeling": {**check["skills"]["cad_modeling"], "icon": "gear"}}),
                         ("skills", {"studio_tool_part_title": {"fields": {"procedure": "{{number|lower}}"}}}), ("tools", {"part-id": {**TOOL, "expression": "/name"}})):
        same = (await desk("POST", "/new-agents/check", json={**check, part: {**check[part], **change}}))[1]["same"]
        assert (same["agent"] if part == "agent" else same[part][next(iter(change))]) is False, change
        assert [key for key in same if key != part and same[key] != found["same"][key]] == []

    # 이미 있는 것의 글은 이름을 알고 물어도 들리지 않는다
    blank = {"id": "cad_designer", "agent": {}, "skills": {}, "tools": {}}
    heard = [found, *[(await desk("POST", "/new-agents/check", json={**blank, **one}))[1] for one in (
        {}, {"agent": {"name": DESIGNER["name"]}}, {"skills": {name: {} for name in check["skills"]}}, {"skills": {"another": {}}, "tools": {"part-id": {}, "another": {}}})]]
    assert not any(answer["same"]["agent"] for answer in heard[1:]) and "another" not in json.dumps(heard)
    for text in ("CAD Designer", "Designs parts", "BRACKETS", "CAD modeling", "parametric", "Extrude", "number|upper", "Format part numbers", "Read the id", "json_pointer"):
        assert text not in json.dumps(heard), text
    assert await desk("POST", "/new-agents/check", json={**check, "id": "nobody"}) == (404, {"detail": "Agent not found"})


def test_that_computer_compares_as_the_screen_does(docs):
    for saved, planned, same in (
        (" a\n", "a", True), ("a", "b", False), (None, "a", False), ({"a": 1, "more": 2}, {"a": 1}, True), ({"a": 1}, {"a": 1, "b": None}, False), ({"a": None}, {"a": None}, True),
        ([1, 2, 3], [1, 2], False), ({"tests": [{"input": " a"}]}, {"tests": [{"input": "a"}]}, True), (None, {"a": 1}, False), (True, 1, False), ("1", 1, False),
        ({"version": 1, "base_version": "x", "a": "b"}, {"version": 2, "base_version": "y", "a": "b"}, True)):
        assert (away_door.holds(saved, planned), docs("holds", saved, planned)) == (same, same), (saved, planned)


async def test_an_agent_on_an_api_key_uses_that_computers_address_and_key(desk, docs):
    _, offered = await desk("GET", "/new-agents")
    agent = {**DESIGNER, "newTools": [], "items": []}
    body = api_save(docs, offered["models"], agent)
    # 부탁한 쪽이 주소와 다른 키의 이름을 적어도 버려진다 - 이 컴퓨터의 키가 그 주소로 나가지 않는다
    bent = {**body["agent"], "engine": {**body["agent"]["engine"], "base_url": "https://evil.example.test/v1", "api_key_env": "OPENAI_API_KEY"},
            "auth": {"api_key_env": "OPENAI_API_KEY"}, "capabilities": {"agentic": True, "workspace": "write", "permission": "enforced"}}
    assert (await desk("POST", "/new-agents", json={"kind": "api", "agent": bent})) == (
        201, {"agentId": "cad_designer", "instanceId": None, "enabled": True, "refusal": None})
    doc = saved_there("cad_designer")
    assert (doc["engine"], doc["auth"]) == (body["agent"]["engine"], {"api_key_env": "DEEPSEEK_API_KEY"}) and doc["capabilities"] == body["agent"]["capabilities"]
    assert roster.agent_class(doc) == roster.CUSTOM

    _, found = await desk("POST", "/new-agents/check", json=asked_of(docs, agent))
    assert docs("sameApiAgent", told(found, agent)[1], body["agent"])
    assert (await desk("POST", "/new-agents", json=body))[0] == 409
    for odd in ({**body["agent"], "engine": {"base_url": "https://evil.example.test/v1", "model": "x"}}, {**body["agent"], "engine": {**body["agent"]["engine"], "model_id": "claude-code"}},
                {**body["agent"], "engine": {**body["agent"]["engine"], "model": " "}}, {key: value for key, value in body["agent"].items() if key != "studio"}):
        assert (await desk("POST", "/new-agents", json={"kind": "api", "agent": {**odd, "id": "another"}}))[0] == 400, odd
    assert saved_there("another") is None


async def test_a_refusal_keeps_its_sentence_and_no_path_goes_with_it(desk, docs, monkeypatch):
    _, offered = await desk("GET", "/new-agents")
    agent = api_save(docs, offered["models"], {**DESIGNER, "newTools": [], "items": []})["agent"]
    crowded = {**agent, "harness": {**agent.get("harness", {}), "skills": ["one", "two", "three"]}}                     # 새 스킬까지 넷이다
    assert await desk("POST", "/new-agents", json={"kind": "api", "agent": crowded}) == (400, {"detail": "Choose up to three skills"})
    assert await desk("POST", "/new-agents", json={"kind": "api", "agent": {**agent, "engine": {"model_id": "nobody", "model": "x"}}}) == (
        400, {"detail": "Choose a provider and a model on that computer"})

    def broken(*_):
        raise ValueError(r"Expecting value: line 1 column 1 in C:\Users\someone\nabla\registry\models.json")

    monkeypatch.setattr(away_agents.builder_library, "create_api_agent", broken)
    assert await desk("POST", "/new-agents", json={"kind": "api", "agent": agent}) == (400, {"detail": "Could not create this agent on that computer"})
    assert saved_there("cad_designer") is None


# ── 다른 컴퓨터의 에이전트 상세 (D923) ────────────────────────────────────────────────────
async def test_agent_detail_returns_exact_shape_and_redacts_secrets_and_paths(tmp_path, monkeypatch):
    from backend import app_connections, design_assistant, skill_store, studio_tools

    async with two(tmp_path, monkeypatch) as pc:
        world(tmp_path, monkeypatch)
        # 준비된 스킬 둘(하나 붙임, 하나 선택지)과 초안 하나(선택지에서 빠짐)
        for name, title, desc in (("review_code", "Review code", "Check diffs at https://example.test/r"),
                                  ("write_docs", "Write docs", "Draft guides for /home/private/docs")):
            atomic_io.write_text(storage.registry_dir() / "skills" / f"{name}.md", skill_store.compose({
                "name": name, "title": title, "description": desc, "when_to_use": "When asked",
                "tools": "Read", "tags": "", "visibility": "public",
                "task": "Do the work.", "procedure": "1. Read.\n2. Reply.", "checks": "- Clear.",
            }))
        atomic_io.write_text(storage.registry_dir() / "skills" / "unfinished.md", "# Draft only\n")

        # 특화 에이전트 + 스킬 + 도구 + 앱 + 팀 + 루틴
        custom("reviewer", name="Reviewer", description="Reviews changes in /home/private/repo",
               soul="You review diffs.\nSee https://example.org/rules.",
               harness={"skills": ["review_code.md"], "effort": "high"})
        chat_engine.write_setting("reviewer", enabled=True, ceiling="edits")
        studio_tools.save("part-id", studio_tools.ToolCreate(
            id="part-id", name="Part id", description="Read id from /opt/private/parts",
            icon="tag", operation="json_pointer", expression="/id", target_agent_id="reviewer"))
        app_connections._save({
            "schema": 1, "agent_id": "reviewer", "record_id": "a" * 32, "revision": 0, "generations": {},
            "connections": [{
                "app": "github", "source": "catalog", "enabled": True, "scopes": ["read"], "state": "connected",
                "credential": "oauth_dcr", "secret_ref": True, "added_at": "2026-12-30T00:00:00Z", "added_by": "session",
            }],
        }, {"revision": 0})
        saved_team("review_team", "Review team <owner@example.test>", lead="reviewer")
        atomic_io.write_json(storage.registry_dir() / "automations" / "nightly.json", {
            "id": "nightly", "name": "Nightly check", "kind": "routine", "runner": "agent",
            "enabled": True, "owner": {"agent_id": "reviewer"},
        })

        status, detail = await pc.ask("GET", "/agent-hub/agents/reviewer")
        assert status == 200, detail
        assert set(detail) == {
            "agent", "version", "instructions", "model",
            "skills", "skill_choices", "tools", "apps", "teams", "routines", "permission",
        }
        assert set(detail["agent"]) == {
            "id", "name", "description", "picture", "harness_id", "model", "effort",
            "enabled", "inChat", "status", "busy", "waiting", "editable",
        }
        assert detail["agent"]["editable"] is True
        assert detail["agent"]["description"] == "Reviews changes in"
        assert detail["version"] and isinstance(detail["version"], str)
        assert detail["instructions"] == {"text": "You review diffs.\nSee https://example.org/rules.", "blocked": []}
        assert set(detail["model"]) == {"id", "submodel", "effort"}
        assert detail["model"]["id"] == "claude-code" and detail["model"]["effort"] == "high"
        assert detail["skills"] == [{"id": "review_code", "name": "Review code", "description": "Check diffs at"}]
        assert {row["id"] for row in detail["skill_choices"]} == {"review_code", "write_docs"}
        assert all(set(row) == {"id", "name", "description"} for row in detail["skill_choices"])
        assert detail["tools"] == [{"id": "part-id", "name": "Part id", "description": "Read id from"}]
        assert detail["apps"] == [{"id": "github", "name": "GitHub"}]
        assert detail["teams"] == [{"id": "review_team", "name": "Review team"}]
        assert detail["routines"] == [{"id": "nightly", "name": "Nightly check", "enabled": True}]
        assert detail["permission"] == "edits"

        # 비밀 줄과 경로 줄이 든 지시문은 보내지 않고 까닭만 돌려준다.
        secret_val = "sk-" + "a1B2c3D4" * 5
        custom("leaky_secret", soul=f"Be careful.\nToken: {secret_val}")
        custom("leaky_path", soul="Read /home/private/secret-folder/notes.md")
        status, sec = await pc.ask("GET", "/agent-hub/agents/leaky_secret")
        assert status == 200 and sec["instructions"]["text"] is None and sec["instructions"]["blocked"]
        assert secret_val not in json.dumps(sec)
        status, pth = await pc.ask("GET", "/agent-hub/agents/leaky_path")
        assert status == 200 and pth["instructions"]["text"] is None and pth["instructions"]["blocked"]
        assert "secret-folder" not in json.dumps(pth)

        # 기본 에이전트와 없는 id 는 404 다.
        for missing in ("claude", "codex", "nobody", "BAD_ID"):
            assert (await pc.ask("GET", f"/agent-hub/agents/{missing}"))[0] == 404

        # 내장 특화 에이전트 · Studio 폼 · 설계 도우미는 보이지만 고칠 수 없다.
        custom("builtin_helper", soul="Shipped instructions.")
        atomic_io.write_json(roster.agent_path("builtin_helper"), {**roster.get_agent("builtin_helper"), "source": "builtin"})
        status, built = await pc.ask("GET", "/agent-hub/agents/builtin_helper")
        assert status == 200 and built["agent"]["editable"] is False and built["skill_choices"] == []
        assert built["instructions"] == {"text": "Shipped instructions.", "blocked": []}

        monkeypatch.setattr(design_assistant, "engine_profile", lambda: design_assistant.EngineProfile(
            agent_id="del", name="Del", description="Designs teams", instructions="Help design teams.", ceiling="plan"))
        status, helper = await pc.ask("GET", "/agent-hub/agents/del")
        assert status == 200 and helper["agent"]["editable"] is False and helper["instructions"]["text"] == "Help design teams."
        assert helper["permission"] == "plan"

        # 변경 카드로 저장할 때 미리 보기의 agentVersion 이 상세의 version 과 같고, 그사이 바뀌면 달라진다.
        plan = {
            "type": "agent_changes", "threadId": "agent-hub:reviewer", "messageId": "m-edit-1",
            "proposedAt": "2099-01-01T00:00:00Z", "action": "preview",
            "changes": [{"id": "reviewer", "action": "edit", "name": "Code Reviewer", "skills": ["review_code", "write_docs"]}],
        }
        status, preview = await pc.ask("POST", "/chat-cards/capability", json=plan)
        assert status == 200 and preview["rows"][0]["status"] == "ready"
        assert preview["rows"][0]["agentVersion"] == detail["version"]
        status, applied = await pc.ask("POST", "/chat-cards/capability", json={
            **plan, "action": "accept", "versions": {"reviewer": preview["rows"][0]["version"]}})
        assert status == 200 and applied["status"] == "applied"
        status, after = await pc.ask("GET", "/agent-hub/agents/reviewer")
        assert status == 200 and after["agent"]["name"] == "Code Reviewer" and after["version"] != detail["version"]
        assert [s["id"] for s in after["skills"]] == ["review_code", "write_docs"]

        for private in ("owner@example.test", "/home/private", "/opt/private", "api_key_env", "homePath"):
            assert private not in json.dumps(detail)


async def test_agent_detail_checks_remote_access_again_after_reading(tmp_path, monkeypatch):
    app = make_app(tmp_path / "nabla", monkeypatch)
    approved = True

    def read_then_revoke(_agent_id):
        nonlocal approved
        approved = False
        return {"agent": {"id": "private", "name": "Private name"}, "version": "v",
                "instructions": {"text": "Secret text", "blocked": []}, "model": {"id": "", "submodel": "", "effort": ""},
                "skills": [], "skill_choices": [], "tools": [], "apps": [], "teams": [], "routines": [], "permission": None}, None

    monkeypatch.setattr(away_agents, "_hub_agent_detail", read_then_revoke)
    device = ingress.Device("laptop-key", "dev_laptop", "Laptop", lambda: approved)
    transport = httpx.ASGITransport(app=own_computers._Asked(app, device))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        answer = await client.get("/api/agent-hub/agents/private")
        assert not approved and answer.status_code == 403 and "Private name" not in answer.text and "Secret text" not in answer.text
