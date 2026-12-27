"""연결의 소유 구역(D550) - 저장의 규칙과 CLI. 기억이 그 구역으로 갈리는 것은 `tests/memory/test_db_memory_connection_tenant.py` 가 잰다."""
from __future__ import annotations

import pytest

from backend import cli, tasks


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    (tmp_path / "registry").mkdir()
    return tmp_path


def body(**extra) -> dict:
    return {"kind": "personal", "service": "muse", "can": {"report": True}, "allow": {"max_permission": "plan"}, **extra}


def test_a_connection_without_a_tenant_keeps_exactly_its_old_shape(root):
    doc = tasks.put_connection("muse", body())
    assert "tenant" not in doc and "tenant" not in tasks.get_connection("muse")
    assert tasks.connection_memory_owner(doc) is None


@pytest.mark.parametrize("tenant, owner", [("acme", "tenant:acme"), ("a", "tenant:a"), ("team-7", "tenant:team-7"), ("x" * 48, "tenant:" + "x" * 48), ("owner", "tenant:owner")])
def test_a_valid_tenant_is_saved_and_names_the_memory_owner(root, tenant, owner):
    doc = tasks.put_connection("muse", body(tenant=tenant))
    assert doc["tenant"] == tenant and tasks.get_connection("muse")["tenant"] == tenant
    assert tasks.connection_memory_owner(doc) == owner
    assert len(owner) <= 64                                          # `memory_entries.owner_id` 의 길이 안이다


@pytest.mark.parametrize("tenant", ["", "Acme", "-acme", "a_b", "a b", "a/b", "../x", "x" * 49, 7, True, ["acme"], {"id": "acme"}])
def test_a_malformed_tenant_is_refused_and_does_not_echo_the_value(root, tenant):
    with pytest.raises(tasks.Invalid) as refused:
        tasks.put_connection("muse", body(tenant=tenant))
    assert "tenant is 1-48" in str(refused.value) and (not isinstance(tenant, str) or not tenant or tenant not in str(refused.value))
    assert tasks.get_connection("muse") is None


@pytest.mark.parametrize("kind", ["local", "service"])
def test_only_a_personal_connection_takes_a_tenant(root, kind):
    with pytest.raises(tasks.Invalid, match="personal-agent connections only"):
        tasks.put_connection("conn", {"kind": kind, "service": "other", "tenant": "acme", "allow": {"agents": [], "max_permission": "plan"}})


def test_a_tenant_cannot_change_and_a_put_that_leaves_it_out_keeps_it(root):
    tasks.put_connection("muse", body(tenant="acme"))
    with pytest.raises(tasks.Conflict, match="cannot change"):
        tasks.put_connection("muse", body(tenant="other"))
    assert tasks.get_connection("muse")["tenant"] == "acme"
    kept = tasks.put_connection("muse", body(can={"report": True, "library": True}))     # 칸을 빠뜨린 화면의 저장이 격리를 풀지 못한다
    assert kept["tenant"] == "acme" and kept["can"]["library"] is True
    assert tasks.put_connection("muse", {**tasks.get_connection("muse")})["tenant"] == "acme"   # 읽은 문서를 그대로 PUT 해도 된다


def test_an_existing_connection_cannot_be_given_a_tenant(root):
    """나중에 붙이면 그 연결이 이미 쓴 기억이 주인의 범위에 남아 계속 나눠 쓰이는데 격리된 줄 알게 된다 - 구역은 만들 때만 정한다."""
    tasks.put_connection("muse", body())
    with pytest.raises(tasks.Conflict, match="set when it is created"):
        tasks.put_connection("muse", body(tenant="acme"))
    assert "tenant" not in tasks.get_connection("muse")
    assert "tenant" not in tasks.put_connection("muse", body(can={"report": True, "library": True}))     # 칸이 없는 저장은 그대로 된다


def test_changing_the_memory_tools_keeps_the_tenant(root):
    tasks.put_connection("muse", body(tenant="acme"))
    doc, changed = tasks.set_connection_memory("muse", "read")
    assert changed is True and doc["tenant"] == "acme" and tasks.get_connection("muse")["tenant"] == "acme"


@pytest.mark.parametrize("bad", ["NOT A TENANT", "x" * 200, 7, ["acme"]])
def test_a_hand_edited_tenant_never_reads_as_the_owner(bad):
    with pytest.raises(ValueError):
        tasks.connection_memory_owner({"id": "muse", "tenant": bad})


def test_the_cli_sets_the_tenant_on_a_personal_connection(root, capsys):
    assert cli.main(["connections", "add", "muse", "--kind", "personal", "--service", "muse", "--tenant", "acme"]) == 0
    assert tasks.get_connection("muse")["tenant"] == "acme"
    capsys.readouterr()


def test_the_cli_refuses_a_tenant_on_other_kinds_and_on_a_research_connection(root, capsys):
    assert cli.main(["connections", "add", "conn", "--memory", "read", "--tenant", "acme"]) == 2
    assert "personal-agent connections only" in capsys.readouterr().err
    assert cli.main(["connections", "add", "research-scan-x", "--research-scan", "--tenant", "acme"]) == 2
    assert "--tenant" in capsys.readouterr().err
    assert tasks.get_connection("conn") is None and tasks.get_connection("research-scan-x") is None


def test_the_cli_reports_a_malformed_tenant_with_a_usage_error(root, capsys):
    assert cli.main(["connections", "add", "muse", "--kind", "personal", "--tenant", "NOT VALID"]) == 2
    err = capsys.readouterr().err
    assert "tenant is 1-48" in err and "NOT VALID" not in err
