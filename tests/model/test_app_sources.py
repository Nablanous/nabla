"""특화 에이전트가 쓰는 앱을 찾는 한 자리(D861, `app_sources`) - 카탈로그의 줄은 그대로이고, 목록의 앱은 만든 곳이 읽기만 한다고 적은 권한으로만 나온다."""
from __future__ import annotations

import copy
import json
import re
from urllib.parse import urlsplit

import pytest

from _optional import needs
from _paths import REPO_ROOT
from backend import app_capabilities, app_catalog, app_connections, app_directory, app_sources, chat_engine

CHECKED = json.loads(app_sources.PATH.read_text(encoding="utf-8"))["apps"]
LISTED = {row["id"]: row for row in app_directory.list_apps()}
READ = REPO_ROOT / "toolbase" / "evidence" / "read" / "apps"
#: 토큰을 다시 받게 할 뿐 앱에 닿는 권한이 아니다(OpenID Connect)
STAY_SIGNED_IN = "offline_access"


def site(url):
    return ".".join(urlsplit(url).hostname.split(".")[-2:])


def test_the_catalog_apps_come_through_unchanged_and_first():
    catalog = app_catalog.list_apps()
    assert app_sources.list_apps()[:len(catalog)] == catalog
    assert [app_sources.get(row["id"]) for row in catalog] == catalog
    assert all("reads_only" not in row for row in catalog)


def test_every_checked_app_is_attachable_and_the_rest_of_the_list_is_as_it_was():
    rows = {row["id"]: row for row in app_sources.directory()}
    assert list(rows) == list(LISTED)
    ready = {ident for ident, row in rows.items() if row["available"]}
    assert ready == {app["id"] for app in CHECKED} and len(ready) == len(CHECKED)
    assert {ident: row for ident, row in rows.items() if ident not in ready} == {ident: row for ident, row in LISTED.items() if ident not in ready}
    assert app_sources.get("figma") is None and app_sources.get("nothing") is None


@pytest.mark.parametrize("app", CHECKED, ids=lambda app: app["id"])
def test_each_permission_is_one_the_publisher_says_only_reads(app):
    row = LISTED[app["id"]]
    assert app["url"] == row["native"]["server"]["url"]                               # 목록의 주소를 고치면 여기도 다시 확인해 고친다 - 그때까지 그 앱은 붙지 않는다
    said = [scope for line in app["says"] for scope in line["scopes"]]
    assert app["scopes"] and set(app["scopes"]) - {STAY_SIGNED_IN} == set(said) - {STAY_SIGNED_IN} and len(set(app["scopes"])) == len(app["scopes"])
    assert not [scope for scope in app["scopes"] if re.search(r"write|delete|admin|manage|create|update|edit|send", scope, re.IGNORECASE)]
    for line in app["says"]:
        assert line["quote"].strip() and site(line["page"]) in {site(app["url"]), site(row["docs_url"])}, line["page"]
    where, reads = urlsplit(app["url"]), urlsplit(app.get("read_only_url", app["url"]))
    assert (reads.scheme, reads.netloc) == ("https", where.netloc) and reads.path.startswith(where.path)
    named = urlsplit(app.get("resource", app["url"]))
    assert named.netloc == where.netloc and where.path.startswith(named.path) and not named.query


@pytest.mark.parametrize("app", CHECKED, ids=lambda app: app["id"])
def test_the_sign_in_accepts_the_name_the_server_gave_itself_when_it_was_read(app):
    """서버가 제 주소가 아닌 이름을 대면 로그인은 그 이름이 여기 적혀 있을 때만 이어진다(`app_oauth.discover`) - 적지 않으면 붙는다고 말한 앱에 로그인할 수 없다."""
    read = sorted((READ / app["id"]).glob("*.json"))
    if not read:
        pytest.skip("no reading of this app is kept here")                              # D859 보다 먼저 실린 앱이거나 `toolbase/` 가 없는 공개판
    sign_in = json.loads(read[-1].read_text(encoding="utf-8"))["sign_in"]
    assert sign_in["registration"] is True and sign_in["resource"].rstrip("/") == app.get("resource", app["url"]).rstrip("/")


@pytest.mark.parametrize("change", [
    lambda row: row["native"]["server"].update(url="https://mcp.airtable.com/v2/mcp"),       # 확인한 주소가 아니다
    lambda row: row["native"].update(families={"claude": {}}),                                 # 만든 곳이 받는 에이전트를 정해 두었다
    lambda row: row["safety"].update(paid=True),                                               # 쓸 때마다 사람의 크레딧이 나간다
])
def test_an_app_that_changed_since_it_was_checked_stays_with_installed_agents(monkeypatch, change):
    rows = copy.deepcopy(list(LISTED.values()))
    change(next(row for row in rows if row["id"] == "airtable"))
    monkeypatch.setattr(app_directory, "list_apps", lambda: copy.deepcopy(rows))
    assert app_sources.get("airtable") is None and app_sources.get("trello") is not None
    assert next(row for row in app_sources.directory() if row["id"] == "airtable")["unavailable_reason"] == app_directory.INSTALLED_ONLY
    saved = {"app": "airtable", "source": "catalog", "scopes": app_sources.get("trello")["scopes"]}
    assert app_connections.attach_problem(saved) == app_connections.UNAVAILABLE_APP           # 앞서 이은 연결은 붙지 않고 까닭을 말한다


def test_a_listed_app_says_that_it_reads_and_nothing_more():
    index = app_connections.catalog_index()
    for app in CHECKED:
        row = index[app["id"]]
        assert chat_engine.supports_read_only(row) and row["server"]["url"] == app.get("read_only_url", app["url"])
        connection = {"app": app["id"], "source": "catalog", "scopes": app["scopes"]}
        assert app_connections.attach_problem(connection, catalog=index) is None
        assert app_connections.attach_problem({**connection, "scopes": [*app["scopes"], "everything:write"]}, catalog=index) == app_connections.READ_ONLY_SCOPES


def test_the_line_of_a_listed_app_names_only_what_an_agent_reads():
    """앱의 설명은 쓰는 일까지 말한다(`Add and finish tasks`). 읽기만 하는 에이전트의 줄에는 읽는 일만 선다."""
    assert set(app_capabilities.READS) == {app["id"] for app in CHECKED}
    for ident, (english, korean) in app_capabilities.READS.items():
        assert re.fullmatch(r"(Check|Find|Look|Search|See) [^.]{1,23}", english) and re.search(r"(읽습|봅)니다$", korean), ident


@needs("backend.mcp")
def test_a_listed_app_is_read_only_wherever_it_is_used():
    from backend.mcp import app_server

    index = app_connections.catalog_index()
    for app in CHECKED:
        row, connection = index[app["id"]], {"app": app["id"], "source": "catalog", "scopes": app["scopes"]}
        for access in ("read", "write"):
            plan = app_server.plan_attach(row, connection, access=access, network="allow", granted_scopes=app["scopes"])
            assert plan == app_server.Attach(app["id"], True, drop_writes=True)
            assert app_server.plan_attach(row, connection, access=access, network="block", granted_scopes=app["scopes"]) == app_server.Skip(app["id"], app_server.DENIED_NETWORK)
            for wrong in ({"granted_scopes": [*app["scopes"], "everything:write"]}, {"granted_scopes": []}, {"granted_scopes": None}):
                assert app_server.plan_attach(row, connection, access=access, network="allow", **wrong) == app_server.Skip(app["id"], app_server.DENIED_READ_ONLY)
            assert isinstance(app_server.plan_attach(row, {**connection, "scopes": []}, access=access, network="allow", granted_scopes=app["scopes"]), app_server.Skip)
