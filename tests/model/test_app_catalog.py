"""앱 카탈로그의 찾기 계약과 호출 사이 데이터 격리를 잰다."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess

import pytest

from backend import app_capabilities, app_catalog

MEDIA = {"higgsfield", "runway", "luma", "suno", "descript", "krea", "fal", "comfy-cloud", "black-forest-labs", "splice"}
APPS = {"github", "slack", "notion", "linear", "google-drive", "filesystem", "playwright", "supabase", "vercel", "wolfram"} | MEDIA


def test_catalog_lists_exactly_the_official_apps():
    rows = app_catalog.list_apps()
    assert isinstance(rows, list)
    assert {row["id"] for row in rows} == APPS
    assert len(rows) == len(APPS)


def test_an_app_that_spends_the_persons_credits_says_so():
    """`paid` 앱은 읽기 전용 호출이 청할 수 없고 화면과 추천이 값이 나간다고 말한다(D809) - 읽기 방식이 따로 없는 앱이다."""
    rows = {row["id"]: row for row in app_catalog.list_apps()}
    assert {app for app, row in rows.items() if row["safety"].get("paid")} == MEDIA
    assert all(rows[app]["safety"]["paid"] is True and rows[app]["read_only"] == {"mode": "none"} for app in MEDIA)


@pytest.mark.parametrize(("category", "expected"), [
    (app_catalog.DEVELOPER, {"github", "linear", "vercel"}),
    (app_catalog.PRODUCTIVITY, {"slack", "notion", "google-drive"}),
    (app_catalog.DATA, {"supabase", "wolfram"}),
    (app_catalog.BROWSER_AND_FILES, {"filesystem", "playwright"}),
    (app_catalog.MEDIA, MEDIA),
    (" developer ", {"github", "linear", "vercel"}),
    ("unknown", set()),
])
def test_category_filters_have_stable_names(category, expected):
    assert {row["id"] for row in app_catalog.list_apps(category=category)} == expected


def test_every_app_has_tags_for_what_it_can_do():
    assert set(app_capabilities.CAPABILITIES) == {row["id"] for row in app_catalog.list_apps()}
    assert all(app_capabilities.CAPABILITIES.values())


def test_category_constants_match_the_gallery_order():
    assert app_catalog.CATEGORIES == ("Developer", "Productivity", "Data", "Browser & files", "Media")


@pytest.mark.parametrize("query", ["  gItHuB  ", "repositories"])
def test_search_matches_names_and_descriptions_without_case_or_outer_spaces(query):
    assert [row["id"] for row in app_catalog.list_apps(query=query)] == ["github"]


def test_category_and_query_intersect_instead_of_overriding_each_other():
    assert [row["id"] for row in app_catalog.list_apps(category="Productivity", query="drive")] == ["google-drive"]
    assert app_catalog.list_apps(category="Data", query="github") == []
    assert app_catalog.list_apps(query="no-such-official-app") == []


@pytest.mark.parametrize("options", [{}, {"query": " "}, {"category": "All"}, {"category": ""}])
def test_empty_search_and_all_category_keep_unavailable_entries(options):
    assert len(app_catalog.list_apps(**options)) == len(APPS)
    assert any(row["id"] == "vercel" and not row["available"] for row in app_catalog.list_apps(**options))


def test_get_returns_one_exact_id_or_none():
    assert app_catalog.get("linear")["name"] == "Linear"
    assert app_catalog.get("LINEAR") is None
    assert app_catalog.get("../linear") is None
    assert app_catalog.get("missing") is None
    assert app_catalog.get("") is None


def test_returns_are_independent_even_for_nested_server_and_safety_fields():
    listed = app_catalog.list_apps()
    github = next(row for row in listed if row["id"] == "github")
    github["server"]["headers"]["X-MCP-Readonly"] = "false"
    github["safety"]["toolsets"].append("actions")
    listed.clear()
    assert app_catalog.get("github")["server"]["headers"]["X-MCP-Readonly"] == "true"
    assert app_catalog.get("github")["safety"]["toolsets"] == ["repos", "issues", "pull_requests"]
    linear = app_catalog.get("linear")
    linear["default_scopes"].append("write")
    assert app_catalog.get("linear")["default_scopes"] == ["read"]


def test_catalog_never_executes_installs_or_probes_the_machine(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Catalog reads must not execute commands or probe apps")

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "run", forbidden)
        patch.setattr(subprocess, "Popen", forbidden)
        patch.setattr(os, "system", forbidden)
        patch.setattr(shutil, "which", forbidden)
        patch.setattr(socket, "create_connection", forbidden)
        patch.setattr(socket.socket, "connect", forbidden)
        assert len(app_catalog.list_apps()) == len(APPS)
        assert app_catalog.get("filesystem")["install_command"].startswith("npx ")


def test_native_blocks_are_independent_copies_too():
    slack = app_catalog.get("slack")
    slack["native"]["families"]["claude"]["oauth"]["client_id"] = "changed"
    slack["native"]["docs"].clear()
    fresh = app_catalog.get("slack")["native"]
    assert fresh["families"]["claude"]["oauth"]["client_id"] == "1601185624273.8899143856786"
    assert fresh["docs"]


def test_apps_without_a_native_route_say_why():
    reasons = {row["id"]: row["native_unavailable"] for row in app_catalog.list_apps() if row["native"] is None}
    assert set(reasons) == {"github", "google-drive"}
    assert all(isinstance(reason, str) and reason for reason in reasons.values())


def test_the_settings_each_app_requires_are_either_filled_by_the_bridge_or_block_it():
    """카탈로그가 적은 설정(`safety.requires_configuration`)과 서버 선언의 자리표시가 맞물린다 - 다리가 채우는 `{workspace}`(Filesystem) 밖의 것은 아무도 채우지
    못해 그 앱을 막는다(Supabase 의 `project_ref`, D661 5). 카탈로그는 하드 스톱이라 고치지 않고 판정(`app_connections.unfilled_settings`)이 말한다."""
    from backend import app_connections

    for row in app_catalog.list_apps():
        required = set((row.get("safety") or {}).get("requires_configuration") or [])
        assert set(app_connections.unfilled_settings(row["server"])) == required - app_connections.BRIDGE_FILLED, row["id"]
    blocked = {row["id"] for row in app_catalog.list_apps() if app_connections.unfilled_settings(row["server"])}
    assert blocked == {"supabase"}
