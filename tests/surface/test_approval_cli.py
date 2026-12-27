"""승인은 웹으로 보내고, 기존 stderr 계약은 정책 none 에서 계속 잠근다."""
import asyncio

import pytest

from backend import approval_policy, cli, cli_api
from backend.tui.service import Service
from _cli_fakes import FakeClient


@pytest.mark.parametrize("mode", ["all", "auto"])
def test_auto_approve_refused_before_workspace_or_run(mode, monkeypatch, capsys):
    monkeypatch.setattr(approval_policy, "load", lambda: {**approval_policy.DEFAULT, "mode": mode})
    args = type("Args", (), {"auto_approve": True})()
    assert asyncio.run(cli._execute({}, "q", args)) == 2
    output = capsys.readouterr()
    assert not output.out
    assert output.err == "Auto-approval is disabled by the approval policy. Approve this in the web app.\n"


def test_tui_gate_approval_403_links_to_web_and_reject_is_unchanged(monkeypatch):
    monkeypatch.setenv("NABLA_WEB_URL", "http://localhost:5194")
    fake = FakeClient({("POST", "/api/runs/run/nodes/gate/approve"): [cli_api.ApiError(403, "Needs a person")],
                       ("POST", "/api/runs/run/nodes/gate/reject"): [{"ok": True}]})
    svc = Service(fake)
    with pytest.raises(cli_api.ApiError, match="Approve this in the web app: http://localhost:5194"):
        svc.answer_gate("run", "gate", True)
    svc.answer_gate("run", "gate", False)


def test_tui_plan_approval_goes_through_the_engine_plan_route_and_403_links_to_the_inbox(monkeypatch):
    """TUI 의 Del 은 엔진 위 Del 이다(D651 3단계) - 계획 승인은 엔진의 계획 길(`POST /api/engine/design/plans/{thread}/approve`, 사람 확인 문)이고 사람이 본
    판 · 지문에 묶인다. 정책이 켜져 브라우저 세션을 요구하면(403) Inbox 의 Design plans 를 가리킨다. 거절도 같은 문이다."""
    monkeypatch.setenv("NABLA_WEB_URL", "http://localhost:5194")
    base = "/api/engine/design/plans/thread-1"
    fake = FakeClient({("POST", base + "/approve"): [cli_api.ApiError(403, "Needs a person"), {"approved": True}],
                       ("POST", base + "/reject"): [cli_api.ApiError(403, "Needs a person")]})
    svc = Service(fake)
    with pytest.raises(cli_api.ApiError, match=r"Approve this in the web app: http://localhost:5194 \(Inbox › Design plans\)"):
        svc.approve_plan("thread-1", 2, "hash")
    assert svc.approve_plan("thread-1", 2, "hash") == {"approved": True}
    assert fake.bodies("POST", base + "/approve") == [{"revision": 2, "planHash": "hash"}] * 2
    with pytest.raises(cli_api.ApiError, match="Inbox › Design plans"):
        svc.reject_plan("thread-1", 2, "hash")


def test_tui_engine_request_accept_403_links_to_the_inbox_and_decline_needs_no_session(monkeypatch):
    """엔진 대화의 승인(accept)은 사람 확인 문이다 - 정책이 켜져 브라우저 세션을 요구하면(403) Inbox 의 Agents waiting for you 를 가리킨다.
    거절(decline)은 일을 줄이는 답이라 토큰으로도 된다(서버의 판정)."""
    monkeypatch.setenv("NABLA_WEB_URL", "http://localhost:5194")
    path = "/api/engine/threads/thread-1/requests/req%3A1"
    fake = FakeClient({("POST", path): [cli_api.ApiError(403, "Needs a person"), {"requestId": "req:1", "status": "resolved"}]})
    svc = Service(fake)
    with pytest.raises(cli_api.ApiError, match=r"Approve this in the web app: http://localhost:5194 \(Inbox › Agents waiting for you\)"):
        svc.answer_request("thread-1", "req:1", "accept")
    assert svc.answer_request("thread-1", "req:1", "decline") is False
    assert fake.bodies("POST", path) == [{"decision": "accept"}, {"decision": "decline"}]
