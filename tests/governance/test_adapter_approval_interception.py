"""모든 어댑터의 승인 가로채기 분류. 새 CLI나 미실측 ACP는 시작 승인을 비껴 가지 않는다."""
import pytest

from backend.executor import adapters


@pytest.mark.parametrize("permission", ["full", "edits", "plan"])
def test_every_registered_adapter_is_classified(permission):
    for key in adapters._CLI_ADAPTERS:
        assert adapters.intercepts_all_tools({"adapter": key}, permission) is (key == "claude")
    for key in adapters._API_ADAPTERS:
        assert adapters.intercepts_all_tools({"interface": "api", "api": {"format": key}}, permission) is True


def test_new_cli_and_unknown_api_fail_closed(monkeypatch):
    monkeypatch.setitem(adapters._CLI_ADAPTERS, "future-cli", adapters._CLI_ADAPTERS["external"])
    assert adapters.intercepts_all_tools({"adapter": "future-cli"}, "full") is False
    assert adapters.intercepts_all_tools({"interface": "api", "api": {"format": "unknown"}}, "full") is False


def test_acp_requires_a_measured_true_for_this_permission():
    entry = {"adapter": "acp", "acp": {"permission_levels": {"full": "enforced"}, "asks_all_tools": {"edits": True, "full": "true"}}}
    assert adapters.intercepts_all_tools(entry, "edits") is True
    assert adapters.intercepts_all_tools(entry, "full") is False
    assert adapters.intercepts_all_tools(entry, "plan") is False
