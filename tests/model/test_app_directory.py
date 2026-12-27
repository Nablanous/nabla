"""공식 앱 목록(D727)은 카탈로그와 겹치지 않고, 앱마다 발행사의 https 주소와 안내 페이지가 있다."""
from urllib.parse import urlsplit

import pytest

from backend import app_catalog, app_directory, native_apps

APPS = app_directory.list_apps()


def test_no_app_is_listed_twice():
    ids = [app["id"] for app in (*app_catalog.list_apps(), *APPS)]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("app", APPS, ids=lambda app: app["id"])
def test_an_app_is_one_https_server_with_a_guide_and_a_plain_line(app):
    for url in (app["native"]["server"]["url"], app["docs_url"]):
        parts = urlsplit(url)
        assert parts.scheme == "https" and parts.hostname and not parts.username, url
    assert app["description"] and len(app["description"]) <= 60 and not app["description"].endswith(".")
    assert any(native_apps.offer_for(app, route.family) for route in native_apps.ROUTES.values())


def test_an_app_checked_later_or_that_spends_credits_says_so():
    heygen, figma = app_directory.get("heygen"), app_directory.get("figma")
    assert heygen["verified_at"] > figma["verified_at"] and [heygen["safety"]["paid"], figma["safety"]["paid"]] == [True, False]
