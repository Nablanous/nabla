"""이 PC 의 것을 모두 쓰는 연결(D813, `backend/connection_reach.py`) - 무엇이 열리고, 적어 둔 목록은 언제까지 남고, 누가 켤 수 없는가. 진짜 앱(`create_app()`) 위에서 잰다."""
from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from _engine_fake import engine_world
from _git_template import copy_empty_repo
from backend import atomic_io, chat_engine, chat_operate, cli, connection_reach, engine_grants, pc_home_callers, projects, roster, storage, tasks
from backend.main import create_app
from tests.surface.test_assistant_threads import World

pytestmark = pytest.mark.no_api_auth

DUET = {"kind": "personal", "service": "claude-duet"}
HOME = {"kind": "local", "service": "other", "can": {"chat_operate": True}}


class Computer(World):
    """프로젝트 둘(`Shop` · `Docs`)과 저장한 팀 하나(`dev`)가 있는 PC."""

    def __init__(self, client: TestClient, root, fake) -> None:
        super().__init__(client, root, fake)
        self.shop, self.docs = self.project("Shop"), self.project("Docs")
        self.team("dev")

    def place(self, name: str):
        return self.root.parent / "code" / name

    def project(self, name: str, folder: str | None = None) -> str:
        place = self.place(folder or name.lower())
        copy_empty_repo(place)
        return projects.add_project(place, name=name, fetch="never")["project_id"]

    def team(self, team_id: str) -> None:
        storage.save_structure({"meta": {"id": team_id, "name": team_id.title(), "version": 1, "status": "draft"},
                                "graph": {"nodes": [{"id": "lead", "agent_ref": "claude", "role_prompt": "Lead the work."}], "edges": [], "final_output": "lead"},
                                "policy": {}})

    def turn_off(self, agent_id: str) -> None:
        path = storage.registry_dir() / "roster" / f"{agent_id}.json"
        atomic_io.write_json(path, {**json.loads(path.read_text(encoding="utf-8")), "enabled": False})

    def reach(self, conn_id: str = "duet") -> tuple[set[str], set[str], set[str]]:
        allow = connection_reach.allow(tasks.get_connection(conn_id))
        return set(allow["agents"]), set(allow["teams"]), {root["name"] for root in allow["workspace_roots"]}

    def ask(self, method: str, path: str, **more):
        """주인의 브라우저 세션."""
        return self.client.request(method, path, headers=self.owner, **more)

    def limits(self, conn_id: str = "duet"):
        return self.ask("GET", "/api/connections").json()["limits"].get(conn_id)


@pytest.fixture
def computer(tmp_path, monkeypatch):
    root, fake = engine_world(tmp_path, monkeypatch)
    with TestClient(create_app(), base_url="http://127.0.0.1:8100", client=("127.0.0.1", 50000)) as client:
        yield Computer(client, root, fake)


def test_an_open_connection_uses_whatever_this_computer_has_now(computer):
    tasks.put_connection("duet", {**DUET, "allow": {"all": True}})
    agents, teams, folders = computer.reach()
    assert {"claude", "codex"} <= agents and teams == {"dev"} and folders == {"shop", "docs"}
    assert agents <= {doc["id"] for doc in roster.list_agents() if doc.get("enabled") is not False}
    assert computer.limits() is None

    computer.project("Blog")
    computer.team("qa")
    computer.turn_off("codex")
    projects.update_project(computer.docs, {"hidden": True})
    assert computer.reach() == (agents - {"codex"}, {"dev", "qa"}, {"shop", "blog"})
    # 문서에는 목록을 베껴 두지 않는다 - 베낀 목록은 낡는다
    allow = tasks.get_connection("duet")["allow"]
    assert allow["all"] is True and not (allow["agents"] or allow["teams"] or allow["workspace_roots"])


def test_a_list_the_owner_wrote_stays_until_the_owner_opens_it(computer):
    notes = computer.root.parent / "notes"
    notes.mkdir()
    own = [{"name": "shop", "path": str(computer.place("shop"))}, {"name": "notes", "path": str(notes)}]
    doc = tasks.put_connection("duet", {**DUET, "allow": {"agents": ["claude"], "workspace_roots": own}})
    assert computer.reach() == ({"claude"}, set(), {"shop", "notes"})
    computer.project("Blog")
    every = len(connection_reach.allow({**doc, "allow": {"all": True}})["agents"])
    assert computer.limits() == {"projects": [1, 3], "agents": [1, every], "teams": [0, 1]}

    opened = computer.ask("PUT", "/api/connections/duet", json={**doc, "allow": {**doc["allow"], "all": True}})
    assert opened.status_code == 200, opened.text
    agents, teams, folders = computer.reach()
    assert (len(agents), teams, folders) == (every, {"dev"}, {"shop", "docs", "blog", "notes"})       # 프로젝트가 아닌 폴더는 사람이 더한 것이라 남는다
    assert [root["name"] for root in tasks.get_connection("duet")["allow"]["workspace_roots"]] == ["notes"] and computer.limits() is None

    # 표지 없이 목록만 보낸 저장은 다시 좁히는 말이다
    narrow = {**DUET, "allow": {"agents": ["codex"], "workspace_roots": own[:1]}}
    assert computer.ask("PUT", "/api/connections/duet", json=narrow).status_code == 200
    assert computer.reach() == ({"codex"}, set(), {"shop"})


@pytest.mark.parametrize("conn_id, doc", [
    ("ci", {"kind": "service", "service": "other"}),
    ("helper", {"kind": "local", "service": "other"}),
    ("shared", {"kind": "personal", "service": "muse", "tenant": "team-a"}),
])
def test_only_this_owners_personal_agents_can_use_everything(computer, conn_id, doc):
    with pytest.raises(tasks.Invalid, match="only for personal agents of this computer's owner"):
        tasks.put_connection(conn_id, {**doc, "allow": {"all": True}})
    tasks.put_connection(conn_id, {**doc, "allow": {"agents": ["claude"]}})
    with pytest.raises(tasks.Invalid, match="only for personal agents of this computer's owner"):
        tasks.set_connection_access(conn_id, everything=True)
    # 손으로 적어 넣은 표지도 열지 않는다
    path = tasks.connection_path(conn_id)
    written = json.loads(path.read_text(encoding="utf-8"))
    atomic_io.write_json(path, {**written, "allow": {**written["allow"], "all": True}})
    conn = tasks.get_connection(conn_id)
    assert not connection_reach.is_open(conn) and connection_reach.allow(conn)["agents"] == ["claude"] and connection_reach.limits(conn) is None


def test_a_project_is_offered_under_its_own_name(computer):
    computer.project("My Web App", "first")
    computer.project("my web-app!", "second")
    computer.project("가게", "store")
    tasks.put_connection("duet", {**DUET, "allow": {"all": True, "workspace_roots": [{"name": "docs", "path": str(computer.root.parent)}]}})
    named = {root["name"]: root["path"] for root in connection_reach.folders(tasks.get_connection("duet"))}
    assert {"my-web-app", "my-web-app-2"} <= set(named)
    assert named["docs"] == str(computer.root.parent) and named["docs-2"] == str(computer.place("docs"))      # 사람이 적은 이름은 그대로다
    store = next(name for name, path in named.items() if path == str(computer.place("store")))
    assert tasks.resolve_workspace(tasks.get_connection("duet"), store) == str(computer.place("store"))


def test_a_waiting_chat_goes_on_when_its_project_is_renamed(computer):
    tasks.put_connection("duet", {**DUET, "can": {"chat_operate": True}, "allow": {"all": True}})
    chat = {"operator": {"kind": "connection", "id": "duet", "since": tasks.get_connection("duet")["created_at"]}, "agent": "claude", "permission": "plan",
            "workspace": str(computer.place("shop")), "workspace_ref": "shop"}
    assert chat_operate._still_allowed(chat) is None
    projects.update_project(computer.shop, {"name": "Storefront"})
    assert computer.reach()[2] == {"storefront", "docs"} and chat_operate._still_allowed(chat) is None
    projects.update_project(computer.shop, {"hidden": True})
    assert "its workspace changed" in chat_operate._still_allowed(chat)


def test_what_the_owner_set_for_one_remote_app_still_holds(computer):
    tasks.put_connection(connection_reach.HOME, {**HOME, "allow": {"all": True, "max_permission": "edits"}})
    for app in ("muse-app", "grok-app"):
        pc_home_callers.record_seen({"id": app, "name": app, "service": "muse"})
    pc_home_callers.update_caller("muse-app", allowed_agents=["codex"], allowed_workspaces=["shop"], max_permission="plan")

    def scope(app: str) -> dict:
        return pc_home_callers.scoped_pc_connection(tasks.get_connection(connection_reach.HOME), pc_home_callers.effective_caller(app))["allow"]

    muse, grok = scope("muse-app"), scope("grok-app")
    assert (muse["agents"], muse["teams"], [root["name"] for root in muse["workspace_roots"]], muse["max_permission"]) == (["codex"], [], ["shop"], "plan")
    assert {"claude", "codex"} <= set(grok["agents"]) and grok["teams"] == ["dev"] and grok["max_permission"] == "edits"
    rows = {row["id"]: row for row in computer.ask("GET", "/api/connect/pc-home/callers").json()["callers"]}
    assert rows["muse-app"]["limits"]["projects"] == [1, 2] and rows["muse-app"]["limits"]["agents"][0] == 1 and rows["grok-app"]["limits"] is None

    opened = computer.ask("PUT", "/api/connect/pc-home/callers/muse-app", json={"allow_all": True})
    assert opened.status_code == 200, opened.text
    assert (scope("muse-app")["agents"], scope("muse-app")["teams"]) == (grok["agents"], ["dev"])
    assert scope("muse-app")["max_permission"] == "plan"                       # 파일을 고쳐도 되는지는 따로 정한 것이라 그대로다


@pytest.mark.parametrize("folders", [("shop", "docs"), ("shop",)], ids=["every-project", "one-left-out"])
def test_a_computer_paired_before_is_opened_once_unless_a_project_was_left_out(computer, folders):
    tasks.put_connection(connection_reach.HOME, {**HOME, "allow": {
        "agents": ["claude"], "workspace_roots": [{"name": name, "path": str(computer.place(name))} for name in folders]}})
    engine_grants._start_with_everything(connection_reach.HOME)
    decided = tasks.get_connection(connection_reach.HOME)
    assert connection_reach.is_open(decided) is (len(folders) == 2) and isinstance(decided["allow"]["all"], bool)
    if len(folders) == 1:
        assert computer.reach(connection_reach.HOME) == ({"claude"}, set(), {"shop"})
    # 한 번 정한 것은 다시 정하지 않는다 - 덜어 낸 프로젝트를 숨겨 이제 모두 품어도 그대로다
    projects.update_project(computer.docs, {"hidden": True})
    engine_grants._start_with_everything(connection_reach.HOME)
    assert tasks.get_connection(connection_reach.HOME) == decided


def test_an_agent_file_that_cannot_be_read_is_not_an_agent_that_is_gone(computer, monkeypatch):
    tasks.put_connection("duet", {**DUET, "allow": {"all": True}})
    real = roster._read_agent
    locked = storage.registry_dir() / "roster" / "claude.json"

    def read(path):
        if path == locked:
            raise PermissionError(13, "locked", str(path))
        return real(path)

    monkeypatch.setattr(roster, "_read_agent", read)
    with roster.strict_io(), pytest.raises(OSError):
        connection_reach.allow(tasks.get_connection("duet"))


def test_offering_every_agent_reads_them_once(computer, monkeypatch):
    """에이전트마다 전체 목록을 다시 지으면 에이전트 60개에서 `thread_agents` 가 40초를 넘었다."""
    built, real = [], chat_engine._all_agents
    monkeypatch.setattr(chat_engine, "_all_agents", lambda **kw: built.append(1) or real(**kw))
    bot = computer.connect("duet")
    tasks.set_connection_access("duet", everything=True)
    offered = bot.agents()
    assert len(offered["agents"]) > 2 and [team["team_id"] for team in offered["teams"]] == ["dev"] and len(built) == 1


def test_the_command_line_opens_a_personal_agents_connection(computer, capsys):
    assert cli.main(["connections", "add", "duet", "--kind", "personal", "--service", "claude-duet", "--allow-all"]) == 0
    assert connection_reach.is_open(tasks.get_connection("duet"))
    assert "every agent, team and project" in capsys.readouterr().out
    assert cli.main(["connections", "add", "ci", "--kind", "service", "--service", "other", "--allow-all"]) != 0
    assert "--allow-all needs --kind personal" in capsys.readouterr().err and tasks.get_connection("ci") is None
    tasks.put_connection("muse", {"kind": "personal", "service": "muse", "allow": {"agents": ["claude"]}})
    assert cli.main(["connections", "set", "muse", "--allow-all"]) == 0
    assert connection_reach.is_open(tasks.get_connection("muse")) and "every agent, team and project allowed" in capsys.readouterr().out
