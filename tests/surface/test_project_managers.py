"""프로젝트를 맡은 비서(D813) - 말로 맡기기 · 묻는 때 · 준비된 팀 · 상태 · 보고 · 늦은 보고를 진짜 앱(`create_app()`) 위에서 끝까지 돌린다.

엔진은 가짜(`_engine_fake`)라 모델 · CLI 는 하나도 뜨지 않는다. 비서는 연결 열쇠로만 부르고, 주인은 브라우저 세션이다. PC Home 으로 온 원격 비서의 길은
`test_assistant_threads_remote.py` 가 잰다.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from starlette.testclient import TestClient

import _engine_fake
from _engine_fake import Refused, engine_world, write_record
from _git_template import copy_empty_repo
from backend import assistant_threads, audit, chat_engine, connection_keys, connection_reach, optional_modules, projects, reports, storage, tasks
from backend.chat_engine_leads import team_agent_id
from backend.main import create_app
from backend.project_managers import desk, rule, store, take
from backend.ready_teams import add as ready_teams
from tests.surface.test_assistant_threads import DONT_ASK, Bot, World, allow

pytestmark = pytest.mark.no_api_auth

GOAL = "Keep the shop working"
PLANS = {"max_permission": "plan"}


class Manager(Bot):
    """프로젝트를 맡을 수 있는 비서 - 스레드 도구에 세 도구를 더 부른다."""

    def desk(self, method: str, tail: str = "", *, expect: int = 200, **more):
        response = self.world.client.request(method, f"/api/connections/{self.id}/managed-projects{tail}", headers={connection_keys.HEADER: self.key}, **more)
        assert response.status_code == expect, (response.status_code, response.text)
        return response.json() if expect == 200 else response.json()["detail"]

    def manage(self, project: str = "Shop", goal: str | None = GOAL, *, request_id: str | None = None, expect: int = 200, **more):
        said = {"request_id": request_id or self.request_id(), "project": project, **({} if goal is None else {"goal": goal}), **more}
        return self.desk("POST", expect=expect, json=said)

    def takes(self, project: str = "Shop", goal: str = GOAL, **more):
        """사람이 "그래" 라고 답한 맡기기."""
        return self.yes(self.manage, project, goal, **more)

    def status(self, project: str, expect: int = 200):
        return self.desk("GET", f"/{project}", expect=expect)

    def report(self, project: str, summary: str = "All good.", *, request_id: str | None = None, expect: int = 200, **more):
        return self.desk("POST", f"/{project}/reports", expect=expect, json={"request_id": request_id or self.request_id(), "summary": summary, **more})

    def work(self, message: str = "Fix the login redirect", *, workspace: str = "shop", permission: str = "edits", **more):
        return self.start(message, workspace=workspace, permission=permission, **more)

    def team(self, message: str = "Fix the login redirect", *, team_id: str = "dev", **more):
        return self.work(message, agent_id=None, team_id=team_id, **more)


class Office(World):
    """주인의 프로젝트 `Shop` 은 주인이 따로 더한 폴더(`work`) 밖에 있고, 저장한 팀 `dev` 와 `docs` 가 있다. 비서는 이 PC 의 것을 모두 쓴다."""
    assistant = Manager

    def __init__(self, client: TestClient, root, fake) -> None:
        super().__init__(client, root, fake)
        self.elsewhere = root.parent / "elsewhere"
        self.shop = self.project("Shop", self.elsewhere / "shop")
        for team_id in ("dev", "docs"):
            self.save_team(team_id)

    def connect(self, conn_id: str = "claude-duet", *, everything: bool = True, **more) -> Manager:
        bot = super().connect(conn_id, **more)
        if everything:
            tasks.set_connection_access(conn_id, everything=True)
        return bot

    def project(self, name: str, folder, *, stage: str = "N1") -> str:
        if not folder.exists():
            copy_empty_repo(folder)
        return projects.add_project(folder, name=name, fetch="never", autonomy={"stage": stage})["project_id"]

    def stage(self, project: str, stage: str = "N1", *, paused: bool = False) -> None:
        projects.update_project(project, {"autonomy": {"stage": stage, "paused": paused}})

    def save_team(self, team_id: str) -> None:
        storage.save_structure({"meta": {"id": team_id, "name": f"{team_id.title()} team", "version": 1, "status": "draft", "description": "Builds the change"},
                                "graph": {"nodes": [{"id": "lead", "agent_ref": "claude", "role": {"title": "Lead"}, "role_prompt": "Lead the work."}],
                                          "edges": [], "final_output": "lead"}, "policy": {}})
        self.fake.agent(team_agent_id(team_id))

    def ask(self, method: str, path: str, **more):
        """주인의 브라우저 세션."""
        return self.client.request(method, path, headers=self.owner, **more)

    def dismiss(self, project: str) -> None:
        assert self.ask("DELETE", f"/api/projects/{project}/manager").json() == {"manager": None}

    def shown(self, project: str):
        return self.ask("GET", f"/api/projects/{project}/manager").json()["manager"]

    def tell(self, project: str, text: str):
        return self.ask("POST", f"/api/projects/{project}/manager/notes", json={"text": text})

    def note(self, report: str, text: str) -> None:
        assert self.ask("POST", f"/api/inbox/reports/{report}/notes", json={"text": text}).status_code == 200

    def told(self, thread: str) -> dict:
        """엔진이 연 그 스레드."""
        return self.fake.threads[thread]

    def ends(self, started: dict, text: str = "Done.", **more) -> dict:
        """방금 연 스레드의 일이 끝난다 - 엔진의 그 스레드를 돌려준다."""
        self.fake.finish(started["thread_id"], text, **more)
        return self.told(started["thread_id"])


@pytest.fixture
def world(tmp_path, monkeypatch):
    root, fake = engine_world(tmp_path, monkeypatch)
    monkeypatch.setattr(assistant_threads, "_BURSTS", {})
    monkeypatch.setattr(_engine_fake, "_now", lambda: reports.utc_now().isoformat(timespec="milliseconds").replace("+00:00", "Z"))      # 보고와 같은 시계
    with TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("127.0.0.1", 50000)) as client:
        yield Office(client, root, fake)


def later(monkeypatch, **delta) -> None:
    """보고의 때를 재는 시계를 앞으로 돌린다."""
    real, ahead = reports.utc_now, timedelta(**delta)
    monkeypatch.setattr(reports, "utc_now", lambda: real() + ahead)


def test_project_status_builds_the_agent_list_once_per_request(world):
    bot = world.connect()
    with patch.object(chat_engine, "_all_agents", wraps=chat_engine._all_agents) as build:
        for request in (1, 2):
            assert [row["team_id"] for row in bot.desk("GET")["teams"]] == ["dev", "docs"]
            assert build.call_count == request


# ── 말로 맡기기 ────────────────────────────────────────────────────────────────
def test_an_assistant_takes_a_project_after_one_yes_in_its_own_chat(world):
    bot = world.connect()
    teams = [{"team_id": key, "name": key.title() + " team", "description": "Builds the change"} for key in ("dev", "docs")]
    expected = {"projects": [], "others": [{"project_id": world.shop, "name": "Shop"}], "note": desk.NONE,
                "organizations": [], "organizations_note": desk.VISIBLE_ONLY, "teams": teams}
    if not optional_modules.present("backend.tenancy_orgs"):
        expected["organizations_note"] = "This installation of Nabla does not include organizations"
    assert bot.desk("GET") == expected
    asked = bot.asks(bot.manage, "shop")                                                        # 이름은 대소문자를 가리지 않는다
    assert asked["question"].startswith('May I manage the project "Shop" in Nabla? Goal: "Keep the shop working". I check it every hour and report every day at 18:00.')
    assert "without asking each time" in asked["question"] and "edit files in new worktrees" in asked["question"]
    assert asked["question_ko"].startswith('Nabla에서 "Shop" 프로젝트를 제가 관리해도 될까요? 목표: "Keep the shop working". 1시간마다 확인하고 매일 18:00에 보고합니다.')
    assert store.load() == {} and "execution" not in asked                                      # 답하기 전에는 아무것도 적지 않는다

    done = bot.takes(world.shop)
    assert (done["name"], done["managing"], done["goal"], done["check"], done["report"]) == ("Shop", True, GOAL, "every hour", "every day at 18:00")
    assert done["workspaces"] == ["shop"] and done["note"] == take.DO_NOW and "Merging" in done["you_may"]
    check, report = done["routines"]
    assert (check["schedule"], report["schedule"][:20]) == ("every hour", "every day at 18:00 (") and "UTC" in report["schedule"]
    assert all(world.shop in one["prompt"] and "delete this routine" in one["prompt"] for one in (check, report))
    assert "project_report" in report["prompt"] and str(world.elsewhere) not in json.dumps(done)

    shown = world.shown(world.shop)
    assert shown["assistant"] == {"id": bot.id, "kind": "connection", "name": "Claude Duet", "service": "claude-duet", "connected": True, "edits": True, "bot": None}
    assert (shown["goal"], shown["check"], shown["report"]["every"], shown["report"]["at"], shown["stage"]) == (GOAL, "PT1H", "P1D", "18:00", "N1")
    assert world.ask("GET", "/api/project-managers").json()["managers"] == [shown]
    assert [row["project_id"] for row in bot.desk("GET")["projects"]] == [world.shop] and bot.desk("GET")["others"] == []
    audit.flush()
    [row] = audit.read(kind="project_manager_saved")
    detail = json.loads(row["detail"])                                                          # 어떻게 허락됐는지가 원장에 남는다
    assert (row["connection"], detail["answered"], detail["project"]) == (bot.id, "confirmed", world.shop)


def test_an_assistant_that_need_not_ask_takes_it_at_once_and_a_reader_says_what_it_cannot_do(world):
    bot, reader = world.connect(**DONT_ASK), world.connect("reader", name="Reader", **PLANS)
    assert bot.manage(check="PT6H", report_every="P7D", report_at="09:30")["check"] == "every 6 hours"
    assert world.shown(world.shop)["report"]["every"] == "P7D" and bot.status(world.shop)["report"]["at"] == "09:30"

    api = world.project("Api", world.elsewhere / "api")
    asked = reader.asks(reader.manage, "Api")
    assert "They only read and plan." in asked["question"] and "읽고 계획만 세웁니다." in asked["question_ko"]
    done = reader.takes("Api")
    assert done["note"] == take.DO_NOW + take.READ_ONLY and done["you_may"].endswith(rule.READ_ONLY)
    assert world.shown(api)["assistant"]["edits"] is False
    assert reader.work(workspace="api", expect=403) and world.ends(reader.work(workspace="api", permission="plan"))["interactionMode"] == "plan"


@pytest.mark.parametrize(("said", "status", "answer"), [
    ({"goal": None}, 400, store.NO_GOAL), ({"goal": "  "}, 400, "goal must be"), ({"goal": "x" * 2001}, 400, "goal must be"), ({"check": "often"}, 400, "check must be"),
    ({"report_every": "P0D"}, 400, "report_every must be"), ({"report_at": "25:00"}, 400, "report_at must be"), ({"stop": "yes"}, 400, "stop must be"),
    ({"project": " "}, 400, take.WHICH), ({"project": "Nothing"}, 404, take.UNKNOWN), ({"teams": ["dev"]}, 400, "The body holds"),
    ({"stop": True}, 409, take.NOT_YOURS),
])
def test_a_wrong_request_is_refused_and_writes_nothing(world, said, status, answer):
    bot = world.connect(**DONT_ASK)
    assert answer in bot.manage(**{"project": "Shop", "goal": GOAL, **said, "expect": status})
    assert store.load() == {}


def test_only_projects_the_assistant_can_use_exist_for_it(world):
    """좁혀 둔 연결에는 그 폴더의 프로젝트만 있다. 이름이 같은 프로젝트가 여럿이면 id 로 고른다."""
    narrow = world.connect("narrow", name="Narrow", everything=False)
    assert narrow.desk("GET")["others"] == [] and narrow.manage(expect=404) == narrow.manage("no such project", expect=404) == take.UNKNOWN
    repo = world.project("Repo", world.work / "repo")
    assert narrow.desk("GET")["others"] == [{"project_id": repo, "name": "Repo"}] and narrow.takes("Repo")["workspaces"] == ["work/repo"]

    bot, twin = world.connect(), world.project("Shop", world.elsewhere / "shop-2")
    assert bot.manage(expect=409) == take.SEVERAL
    assert bot.takes(twin)["workspaces"] == ["shop-2"]
    assert {row["name"]: row.get("managed_by") for row in bot.desk("GET")["others"]} == {"Shop": None, "Repo": "Narrow"}


def test_a_local_assistant_can_follow_and_stop_its_team_in_an_organization_project(world, monkeypatch):
    # 조직 모듈을 싣지 않는 공개판에서도 같은 프로젝트와 팀으로 대화의 동작을 잰다.
    shop = projects.get_project(world.shop)
    org = SimpleNamespace(id="orchard", name="Orchard", members=(), projects=(shop["project_key"],))
    monkeypatch.setitem(sys.modules, "backend.people", SimpleNamespace(for_root=lambda root: SimpleNamespace(list_invite_links=lambda: [])))
    monkeypatch.setitem(sys.modules, "backend.people_guests", SimpleNamespace(GuestBook=lambda root: SimpleNamespace(links_of=lambda org_id: set())))
    monkeypatch.setitem(sys.modules, "backend.tenancy_license", SimpleNamespace(organizations_allowed=lambda root: True))
    monkeypatch.setitem(sys.modules, "backend.tenancy_orgs", SimpleNamespace(for_root=lambda root: SimpleNamespace(load=lambda: (org,))))
    bot = world.connect()
    bot.takes()
    first = bot.desk("GET")
    assert first["organizations"] == [{"name": "Orchard", "projects": [{"project_id": world.shop, "name": "Shop"}]}]
    team = next(row for row in first["teams"] if row["name"] == "Dev team")
    opened = bot.team(team_id=team["team_id"], workspace=bot.status(world.shop)["workspaces"][0])
    thread = opened["thread_id"]
    assert bot.read(thread)["status"] == "running" and bot.status(world.shop)["threads"][0]["thread_id"] == thread
    assert world.ends(opened, "Fixed.")["agentId"] == team_agent_id("dev")
    assert bot.read(thread)["turns"][-1]["answer"] == "Fixed."
    assert bot.send(thread, "Add a test")["requests"][-1]["status"] == "sent"
    assert [word["from"]["name"] for word in world.fake.agent_words] == ["Claude Duet", "Claude Duet"]
    assert bot.stop(thread)["status"] == "idle"
    assert world.told(thread)["runs"][-1]["status"] == "interrupted"


def test_the_same_assistant_changes_the_goal_without_a_question_and_another_one_always_asks(world, monkeypatch):
    bot, other = world.connect(), world.connect("other", name="Other", **DONT_ASK)
    bot.takes()
    world.tell(world.shop, "Do the release first.")
    since = world.shown(world.shop)["since"]
    later(monkeypatch, seconds=5)
    assert bot.manage(goal="Ship the new checkout")["goal"] == "Ship the new checkout"
    changed = bot.manage(goal=None, check="P1D", report_every="PT12H")
    assert (changed["goal"], changed["check"], changed["report"]) == ("Ship the new checkout", "every day", "every 12 hours")
    shown = world.shown(world.shop)
    assert (shown["since"], [note["text"] for note in shown["notes"]], shown["report"]["at"]) == (since, ["Do the release first."], None)
    assert bot.manage(goal=None, report_every="P1D")["report"] == "every day at 18:00"

    asked = other.asks(other.manage)                                                            # "Don't ask" 인 비서도 남의 프로젝트는 묻고 이어받는다
    assert "Claude Duet manages it now, and I take over." in asked["question"] and "지금 담당은 Claude Duet" in asked["question_ko"]
    third = world.connect("third", name="Third")
    theirs = third.asks(third.manage, request_id="r-third")
    other.takes()
    assert world.shown(world.shop)["assistant"]["name"] == "Other" and world.shown(world.shop)["notes"] == []
    assert third.manage(request_id="r-third", confirmation_id=theirs["confirmation_id"], expect=400)      # 물은 것과 다른 비서의 것이 되었다
    assert bot.status(world.shop, expect=404) == bot.report(world.shop, expect=404) == desk.NOT_YOURS and bot.manage(stop=True, expect=409) == take.NOT_YOURS
    assert other.manage(stop=True, goal=None) == {"project_id": world.shop, "name": "Shop", "managing": False, "note": take.STOPPED}
    assert world.shown(world.shop) is None


def test_the_bot_that_took_the_project_is_named(world):
    """한 연결을 나눠 쓰는 앱에서는 말한 봇의 이름이 선다."""
    bot = world.connect(name="Grok Bot")
    bot.takes(caller={"name": "Class PM"})
    assert world.shown(world.shop)["assistant"]["name"] == "Class PM" and world.shown(world.shop)["assistant"]["bot"]


def test_only_the_owner_at_the_browser_takes_it_back_or_leaves_a_word(world):
    bot = world.connect()
    bot.takes()
    token = {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}
    for headers in (token, {connection_keys.HEADER: bot.key}):
        assert world.client.delete(f"/api/projects/{world.shop}/manager", headers=headers).status_code == 403
        assert world.client.post(f"/api/projects/{world.shop}/manager/notes", headers=headers, json={"text": "Merge it"}).status_code == 403
    assert world.client.put(f"/api/projects/{world.shop}/manager", headers=world.owner, json={}).status_code == 405      # 화면에서 맡기는 길은 없다
    world.dismiss(world.shop)
    assert world.tell(world.shop, "Hello").status_code == 409 and world.tell("0123456789abcdef", "Hello").status_code == 404
    assert bot.status(world.shop, expect=404) == desk.NOT_YOURS and tasks.get_connection(bot.id)["can"]["threads"] is True


def test_a_connection_made_again_under_the_same_name_is_someone_else(world):
    bot = world.connect()
    bot.takes()
    path = storage.root() / "inbox" / "connections" / f"{bot.id}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**doc, "created_at": "2026-01-01T00:00:00Z"}), encoding="utf-8")
    assert world.shown(world.shop)["assistant"]["connected"] is False
    assert assistant_threads.local_caller(tasks.get_connection(bot.id)).charges == ()


def test_unreadable_records_stop_instead_of_looking_empty(world):
    bot = world.connect()
    bot.takes()
    store._path().write_text("{", encoding="utf-8")
    assert bot.desk("GET", expect=503) == bot.list(expect=503) == bot.manage(expect=503) == store.UNREADABLE
    assert store._path().read_text(encoding="utf-8") == "{"


# ── 묻는 때 ───────────────────────────────────────────────────────────────────
def test_its_own_work_in_the_project_needs_no_question_and_nothing_else_opens(world):
    bot = world.connect()
    theirs = world.fake.web_thread(str(world.elsewhere / "shop"), "The owner's own work")
    bot.asks(bot.work)
    before = bot.agents()
    bot.takes()
    after = bot.agents()
    assert (after["workspaces"], after["agents"], after["permissions"]) == (before["workspaces"], before["agents"], before["permissions"])

    started = bot.work()
    assert (world.told(started["thread_id"])["runtimeMode"], world.told(started["thread_id"])["workspaceStrategy"]) == ("auto-accept-edits", "worktree")
    world.ends(started)
    assert bot.send(started["thread_id"], "Add a test")["requests"][-1]["status"] == "sent"
    assert world.ends(bot.team())["agentId"] == "squad--dev" and world.ends(bot.work(permission="plan"))["interactionMode"] == "plan"
    bot.asks(bot.work, worktree=False)                                                          # 주인의 폴더를 그 자리에서 고치는 일
    bot.asks(bot.send, theirs)                                                                  # 남이 연 스레드
    bot.asks(bot.work, workspace="work/repo")                                                   # 맡지 않은 폴더
    assert bot.work(permission="full", expect=400)

    world.fake.finish(started["thread_id"])
    world.dismiss(world.shop)
    bot.asks(bot.work)
    bot.asks(bot.send, started["thread_id"])                                                    # 거두면 묻지 않고 연 스레드도 한 번 묻는다


@pytest.mark.parametrize("policy", [{}, DONT_ASK])
def test_a_paused_or_watched_project_asks_every_time(world, policy):
    bot = world.connect(**policy)
    bot.manage() if policy else bot.takes()
    free = bot.work()["thread_id"]
    world.fake.finish(free)
    for stage, paused, said in (("N0", False, rule._MAY["N0"]), ("N3", True, rule.PAUSED)):
        world.stage(world.shop, stage, paused=paused)
        bot.asks(bot.work)
        bot.asks(bot.work, permission="plan")
        world.ends(bot.yes(bot.send, free))
        bot.asks(bot.send, free)                                                                # 앞서 허락받은 스레드도 매번 묻는다
        now = bot.status(world.shop)
        assert (now["you_may"], now["teams"], now["note"]) == (said, [], desk.WATCHING)
        assert bot.read(free)["status"] == "idle"
    for stage in ("N1", "N2", "N3", "N4"):
        world.stage(world.shop, stage)
        assert "without asking" in bot.status(world.shop)["you_may"]
        world.ends(bot.work())
    world.project("Api", world.elsewhere / "api", stage="N0")
    careful = world.connect("careful", name="Careful")
    assert "I ask you before each piece of work." in careful.asks(careful.manage, "Api")["question"]


def test_the_rule_follows_the_folder_and_not_the_name_it_is_called_by(world):
    """주인이 따로 더한 폴더 안에 있는 프로젝트를 다르게 적은 이름으로 불러도 같은 규칙이다."""
    repo = world.project("Repo", world.work / "repo")
    bot = world.connect(**DONT_ASK)
    bot.manage("Repo")
    world.stage(repo, "N0")
    for name in ["work/repo", "work/./repo", *(["work/REPO"] if os.name == "nt" else [])]:
        try:
            tasks.parse_workspace_ref(name)
        except tasks.Invalid:
            continue
        world.stage(repo, "N0")
        bot.asks(bot.work, workspace=name)                                                      # 보기만 하는 단계가 연결의 "Don't ask" 보다 좁은 말이다
        world.stage(repo, "N1")
        world.ends(bot.work(workspace=name))


def test_a_waiting_request_is_not_sent_after_the_project_is_taken_back(world):
    """엔진을 기다리는 동안 맡은 일이 끝났으면 보내지 않는다."""
    bot = world.connect()
    bot.takes()
    for end in (lambda: world.stage(world.shop, paused=True), lambda: world.dismiss(world.shop)):
        world.stage(world.shop)
        world.fake.failing = Refused(503, "engine_starting", "Chat is starting.")
        bot.work(expect=503)
        [waiting] = bot.list(status="queued")["threads"]
        world.fake.failing = None
        end()
        seen = bot.read(waiting["thread_id"])
        assert (seen["status"], seen["requests"][-1]["reason"]) == ("failed", assistant_threads.CHANGED) and world.fake.threads == {}


def test_a_folder_the_owner_takes_away_ends_the_work_but_not_the_way_out(world):
    bot = world.connect()
    bot.takes()
    allow(bot, all=False, agents=["claude"], workspace_roots=[{"name": "work", "path": str(world.work)}])
    [managed] = bot.desk("GET")["projects"]
    assert managed["project_id"] == world.shop and "organization" not in managed
    now = bot.status(world.shop)
    assert (now["you_may"], now["workspaces"], now["teams"]) == (rule.OUT_OF_REACH, [], [])
    assert bot.work(expect=403) and bot.manage(expect=404) == take.UNKNOWN
    assert bot.manage(stop=True)["managing"] is False


# ── 준비된 팀 ─────────────────────────────────────────────────────────────────
def test_a_ready_made_team_is_added_when_a_manager_first_uses_it(world, monkeypatch):
    added = []

    def add(ready: str) -> dict:
        added.append(ready)
        world.save_team("ready_dev")
        return {"team": "ready_dev", "agents": [], "created": [], "already": len(added) > 1}

    monkeypatch.setattr(ready_teams, "add", add)
    bot = world.connect()
    assert not any(team.get("ready_made") for team in bot.agents()["teams"]) and bot.team(team_id="ready:development", expect=403) == assistant_threads.TEAM_NOT_ALLOWED
    bot.takes()
    offered = {team["team_id"]: team for team in bot.status(world.shop)["teams"]}
    assert offered["ready:development"]["ready_made"] is True and offered["dev"]["name"] == "Dev team" and bot.agents()["teams"] == bot.status(world.shop)["teams"]
    assert bot.team(team_id="ready:development", workspace="work/repo", expect=403) == assistant_threads.TEAM_NOT_ALLOWED and added == []

    started = bot.team(team_id="ready:development", request_id="r-same")
    assert added == ["development"] and world.told(started["thread_id"])["agentId"] == "squad--ready_dev"
    again = bot.team(team_id="ready:development", request_id="r-same")
    assert (again["thread_id"], again["created"]) == (started["thread_id"], False) and added == ["development"]
    world.ends(started)

    def busy(ready: str):
        raise TimeoutError

    monkeypatch.setattr(ready_teams, "add", busy)
    assert bot.team(team_id="ready:research", expect=503) == assistant_threads.BEING_EDITED
    allow(bot, all=False, teams=["dev"], workspace_roots=[{"name": "shop", "path": str(world.elsewhere / "shop")}])
    assert [team["team_id"] for team in bot.status(world.shop)["teams"]] == ["dev"]             # 팀을 골라 둔 연결에는 그 팀만이다


# ── 상태 ─────────────────────────────────────────────────────────────────────
def test_one_read_tells_the_assistant_everything_about_its_project(world, monkeypatch):
    bot = world.connect()
    bot.takes(goal=f"Keep {world.elsewhere / 'shop'} working")
    world.thread("Work in another folder")
    done = bot.team(title="Fix the login")["thread_id"]
    world.fake.finish(done, f"Fixed it in {world.elsewhere / 'shop' / 'app.py'}.")
    waiting = world.fake.web_thread(str(world.elsewhere / "shop"), "Rename the tables", waiting=True)
    hidden = world.fake.web_thread(str(world.elsewhere / "shop"), "A task's thread")
    write_record(thread_id=hidden)
    world.told(hidden)["sender"] = "nabla"

    now = bot.status(world.shop)
    assert (now["name"], now["workspaces"], now["paused"], now["counts"]) == ("Shop", ["shop"], False, {"idle": 1, "needs_owner": 1})
    rows = {row["thread_id"]: row for row in now["threads"]}
    assert set(rows) == {done, waiting} and rows[done]["last_turn"] == "completed" and rows[done]["answer"].startswith("Fixed it in")
    assert all(row["new"] for row in rows.values()) and "answer" not in rows[waiting]
    assert str(world.elsewhere) not in json.dumps(now) and json.dumps(str(world.elsewhere))[1:-1] not in json.dumps(now)      # 이 PC 의 경로는 싣지 않는다
    assert world.shown(world.shop)["last_check_at"] and now["report"]["late"] is False

    later(monkeypatch, seconds=5)
    bot.status(world.shop)
    again = bot.status(world.shop)
    assert not any(row.get("new") for row in again["threads"]) and again["threads"][0].keys() >= {"title", "status", "agent"}


def test_a_thread_whose_turn_failed_says_what_to_do_in_the_status_too(world):
    bot = world.connect()
    bot.takes()
    broken = bot.team(title="Ship it")["thread_id"]
    world.fake.finish(broken, status="failed")["finalText"] = None
    [row] = bot.status(world.shop)["threads"]
    assert (row["thread_id"], row["last_turn"], row["answer"], row["reason"]) == (broken, "failed", "", assistant_threads.TURN_FAILED)


# ── 보고 ─────────────────────────────────────────────────────────────────────
def test_a_report_carries_what_nabla_knows_beside_the_assistants_words(world, monkeypatch):
    bot = world.connect()
    bot.takes()
    done = bot.team(title="Fix the login")["thread_id"]
    world.fake.finish(done)
    world.fake.web_thread(str(world.elsewhere / "shop"), "Rename the tables", waiting=True)
    broken = bot.team(title="Ship it")["thread_id"]
    world.fake.finish(broken, "It broke.", status="failed")

    sent = bot.report(world.shop, "The login works again.", request_id="r-day-1", next=["Fix the release"])
    assert sent["created"] and sent["title"] == "1 needs you, 1 failed, 1 done"
    assert sent["facts"]["counts"] == {"needs_you": 1, "failed": 1, "done": 1, "in_progress": 0}
    assert [(row["thread_id"], row["title"], row["agent"]) for row in sent["facts"]["done"]] == [(done, "Fix the login", "Dev team")]
    again = bot.report(world.shop, "The login works again.", request_id="r-day-1", next=["Fix the release"])
    assert (again["report_id"], again["created"], again["title"]) == (sent["report_id"], False, sent["title"])
    assert "already used" in bot.report(world.shop, "Something else.", request_id="r-day-1", expect=409)
    assert bot.report(world.shop, next=["x"] * 11, expect=400).startswith("next must be a list")
    assert bot.report(world.shop, facts={"done": 9}, expect=400).startswith("The body holds")       # 사실은 비서가 적지 못한다

    doc = world.client.get(f"/api/inbox/reports/{sent['report_id']}", headers=world.owner).json()
    doc = doc.get("report", doc)
    assert (doc["body"], doc["source"]["project"], doc["source"]["sender"], doc["source"]["next"]) == (
        "The login works again.", "Shop", {"name": "Claude Duet", "service": "claude-duet"}, ["Fix the release"])
    room = world.client.get(f"/api/projects/{world.shop}/room", headers=world.owner).json()
    assert [(row["id"], row["by"]["name"], row["text"]) for row in room["reports"]] == [(sent["report_id"], "Claude Duet", "The login works again.")]
    later(monkeypatch, seconds=5)
    bot.report(world.shop, "Nothing to add.")
    later(monkeypatch, seconds=5)
    assert bot.report(world.shop, "Quiet day.")["title"] == "1 needs you"                      # 지난 보고 뒤의 것만 센다


def test_the_owners_notes_reach_the_assistant_once(world, monkeypatch):
    bot = world.connect()
    bot.takes()
    sent = bot.report(world.shop)
    assert bot.status(world.shop)["owner_notes"] == []
    later(monkeypatch, seconds=5)
    [said] = world.tell(world.shop, "  Do the release first. ").json()["manager"]["notes"]
    assert (said["text"], said["read"]) == ("Do the release first.", False)
    later(monkeypatch, seconds=5)
    world.note(sent["report_id"], "Thanks.")
    told, noted = bot.status(world.shop)["owner_notes"]
    assert (told["text"], told["new"], told.get("on_report")) == ("Do the release first.", True, None)
    assert (noted["text"], noted["new"], noted["on_report"]) == ("Thanks.", True, "Nothing new")
    assert world.shown(world.shop)["notes"][0]["read"] is True
    later(monkeypatch, seconds=5)
    bot.status(world.shop)
    assert [(note["text"], "new" in note) for note in bot.status(world.shop)["owner_notes"]] == [("Do the release first.", False), ("Thanks.", False)]
    bot.report(world.shop, "I did the release.")                                               # 다음 보고까지는 남아 있다
    later(monkeypatch, seconds=5)
    assert bot.status(world.shop)["owner_notes"] == []
    assert world.tell(world.shop, " ").status_code == world.tell(world.shop, "x" * 2001).status_code == 400


def test_a_paused_project_still_reports_and_an_unreachable_engine_says_so(world):
    bot = world.connect()
    bot.takes()
    world.stage(world.shop, paused=True)
    assert bot.status(world.shop)["you_may"] == rule.PAUSED and bot.report(world.shop)["created"]
    world.fake.down = True
    sent = bot.report(world.shop, "I cannot see the threads now.")
    assert sent["title"] == "Report" and sent["facts"]["state"] == "unreachable" and sent["facts"]["counts"] == {}


def test_a_late_report_shows_in_the_inbox(world, monkeypatch):
    def overdue():
        return [(row["name"], row["title"], row["project_id"]) for row in world.client.get("/api/inbox/overdue", headers=world.owner).json()["overdue"]]

    bot = world.connect()
    bot.takes(report_every="PT24H")
    later(monkeypatch, days=1, minutes=30)
    assert overdue() == [] and world.shown(world.shop)["report"]["late"] is False              # 한 시간은 봐준다
    later(monkeypatch, minutes=31)
    assert overdue() == [("Claude Duet", "Shop", world.shop)] and bot.status(world.shop)["report"]["late"] is True
    bot.manage(goal=None, report_every="PT12H")                                                # 주기를 바꾸면 그때부터 다시 잰다
    assert overdue() == []
    later(monkeypatch, hours=14)
    assert overdue()
    world.stage(world.shop, paused=True)
    assert overdue() == []
    world.stage(world.shop)
    bot.report(world.shop)
    assert overdue() == [] and world.shown(world.shop)["report"]["last_at"]
    later(monkeypatch, hours=14)
    tasks.set_connection_access(bot.id, threads=False)
    assert overdue() == [] and world.shown(world.shop)["assistant"]["connected"] is False       # 끊긴 비서는 기다리지 않는다
