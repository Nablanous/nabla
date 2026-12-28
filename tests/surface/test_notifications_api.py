"""알림 채널(D182)의 API — 비밀은 `.env` 에만, 정의 · 응답 · 상태 · 감사 · 로그에는 가린 꼴만. 실네트워크는 없다(httpx MockTransport).

시험의 웹훅 주소는 일부러 실제 Slack 꼴(`T…/B…/24자`)을 벗어난다 — 비밀 검색기가 진짜 주소로 오인하지 않게.
"""
from __future__ import annotations

import json
import logging
import os

import httpx
import pytest
from starlette.testclient import TestClient

from backend import atomic_io, audit, notifications, storage
from backend.main import create_app
from backend.notify_delivery import Notifier
from _optional import has

SLACK = "https://hooks.slack.com/services/fixture_team/fixture_hook/not-a-real-token-4321"
SLACK_2 = "https://hooks.slack.com/services/fixture_team/fixture_hook/replaced-token-8765"
BUZZ = "https://fixture.communities.buzz.xyz/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"
BUZZ_SECRET = "fixture-webhook-secret-0042"
SECRETS = ("not-a-real-token-4321", "replaced-token-8765", "3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f", BUZZ_SECRET)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    before = {k for k in os.environ if k.startswith("NOTIFY_")}
    yield tmp_path
    # `credentials.put` 은 저장 즉시 서버 환경에 올린다 — 다음 시험에 새지 않게 걷는다
    for key in {k for k in os.environ if k.startswith("NOTIFY_")} - before:
        os.environ.pop(key, None)


@pytest.fixture
def sent():
    return []


@pytest.fixture
def client(root, sent):
    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, text="ok")

    app = create_app()
    with TestClient(app) as c:
        app.state.notifier = Notifier(transport=httpx.MockTransport(handler), sleep=_no_sleep)
        yield c


async def _no_sleep(_seconds):
    return None


def _disk_text(root) -> str:
    """정의 · 상태 · 감사 — 비밀이 없어야 하는 디스크의 글 전부."""
    audit.flush()
    parts = []
    for p in [root / "config" / "notifications.json", root / "config" / "notifications-state.json",
              *sorted((root / "audit").glob("*.jsonl"))]:
        if p.is_file():
            parts.append(p.read_text(encoding="utf-8"))
    return "\n".join(parts)


def _add_slack(client, url=SLACK, name="Ops alerts"):
    res = client.post("/api/notifications/channels", json={"kind": "slack", "name": name, "url": url})
    assert res.status_code == 200, res.text
    return res.json()


def test_channel_secret_lives_only_in_env_and_responses_are_masked(client, root, caplog):
    caplog.set_level(logging.DEBUG)
    body = _add_slack(client)
    cid = body["channel_id"]
    row = next(c for c in body["channels"] if c["id"] == cid)
    assert row["url"] == {"configured": True, "source": "file", "masked": "hooks.slack.com/••••••••4321", "host_changed": False}
    assert row["env"] == {"url": f"NOTIFY_{cid.upper()}_URL"}
    env_text = (root / ".env").read_text(encoding="utf-8")
    assert f"NOTIFY_{cid.upper()}_URL={SLACK}" in env_text.splitlines()
    listing = client.get("/api/notifications")
    for text in (json.dumps(body), listing.text, _disk_text(root), caplog.text):
        assert not any(s in text for s in SECRETS), text
    stored = json.loads((root / "config" / "notifications.json").read_text(encoding="utf-8"))
    assert stored["channels"][cid] == {"kind": "slack", "name": "Ops alerts", "enabled": True, "host": "hooks.slack.com",
                                      "created_at": stored["channels"][cid]["created_at"],
                                      "updated_at": stored["channels"][cid]["updated_at"]}
    # 레지스트리(추적 파일)에는 아무것도 쓰지 않는다
    assert not (root / "registry").exists() or not any("NOTIFY_" in p.read_text(encoding="utf-8", errors="ignore")
                                                       for p in (root / "registry").rglob("*.json"))


def test_buzz_channel_needs_secret_and_moves_query_secret_to_header_slot(client, root):
    res = client.post("/api/notifications/channels", json={"kind": "buzz", "name": "Team", "url": BUZZ})
    assert res.status_code == 400 and "secret" in res.json()["detail"]
    res = client.post("/api/notifications/channels", json={"kind": "buzz", "name": "Team", "url": f"{BUZZ}?secret={BUZZ_SECRET}"})
    assert res.status_code == 200, res.text
    cid = res.json()["channel_id"]
    row = next(c for c in res.json()["channels"] if c["id"] == cid)
    assert row["url"]["masked"] == "fixture.communities.buzz.xyz/••••••••5e6f" and row["url"]["host_changed"] is False
    assert row["secret"] == {"configured": True, "source": "file", "masked": "••••••••0042"}
    lines = (root / ".env").read_text(encoding="utf-8").splitlines()
    assert f"NOTIFY_{cid.upper()}_URL={BUZZ}" in lines                    # 쿼리는 주소에서 뗐다
    assert f"NOTIFY_{cid.upper()}_SECRET={BUZZ_SECRET}" in lines
    other = "different-secret-0099"
    res = client.post("/api/notifications/channels",
                      json={"kind": "buzz", "name": "Two", "url": f"{BUZZ}?secret={BUZZ_SECRET}", "secret": other})
    assert res.status_code == 400 and "different secrets" in res.json()["detail"]
    assert other not in res.text


@pytest.mark.parametrize("kind,url", [
    ("slack", "http://hooks.slack.com/services/fixture_team/fixture_hook/abcdef"),           # https 만
    ("slack", "https://example.com/services/fixture_team/fixture_hook/abcdef"),             # Slack 호스트만
    ("slack", "https://hooks.slack.com/services/fixture?x=1"),                              # 쿼리 없음
    ("slack", "https://user:pass@hooks.slack.com/services/fixture_team/fixture_hook/abc"),  # 사용자 정보
    ("slack", "https://hooks.slack.com:8443/services/fixture_team/fixture_hook/abcdef"),   # 포트
    ("buzz", "https://127.0.0.1/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"),               # IP 주소
    ("buzz", "https://localhost/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"),               # 로컬 이름
    ("buzz", "https://relay/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"),                   # 점 없는 이름
    ("buzz", "https://0x7f.1/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"),                  # 숫자로 끝나는 이름
    ("buzz", "https://[::1]/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"),                   # IPv6
    ("buzz", "https://fixture.communities.buzz.xyz/api/hooks/x"),                           # /hooks/<UUID> 만
    ("buzz", "https://fixture.communities.buzz.xyz/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f?token=1"),
    ("buzz", "https://fixture.communities.buzz.xyz/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f#frag"),
    ("slack", "https://hooks.slack.com/services/fixture team/x"),                            # 공백
    ("buzz", "https://relay.local/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"),             # 특수 용도 이름
    ("buzz", "https://relay.internal/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"),
    ("buzz", "https://relay.home.arpa/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"),
    ("buzz", "https://127.0.0.1.nip.io/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"),       # IPv4 를 품은 이름
    ("buzz", "https://fixture.communities.buzz.xyz:22/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"),  # 낮은 포트
])
def test_bad_webhook_urls_are_refused_without_echoing_them(client, root, kind, url):
    res = client.post("/api/notifications/channels",
                      json={"kind": kind, "name": "Bad", "url": url, "secret": BUZZ_SECRET if kind == "buzz" else None})
    assert res.status_code == 400, res.text
    assert url not in res.text and "fixture_hook" not in res.text and "3f2b6c1e" not in res.text
    assert not (root / ".env").exists() or "NOTIFY_" not in (root / ".env").read_text(encoding="utf-8")


def test_buzz_relay_on_a_high_port_is_kept(client, root):
    url = "https://relay.fixture-buzz.net:8443/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"
    res = client.post("/api/notifications/channels", json={"kind": "buzz", "name": "Self", "url": url, "secret": BUZZ_SECRET})
    assert res.status_code == 200, res.text
    row = next(c for c in res.json()["channels"] if c["id"] == res.json()["channel_id"])
    assert row["url"]["masked"] == "relay.fixture-buzz.net:8443/••••••••5e6f"


@pytest.mark.parametrize("body", [
    {"name": "Missing kind", "url": SLACK},                                      # 빠진 칸 — pydantic 이면 몸 전체를 되비춘다
    {"kind": "slack", "name": "S", "url": SLACK, "webhook": BUZZ_SECRET},          # 모르는 칸
    {"kind": "slack", "name": 7, "url": SLACK},                                  # 틀린 모양
    [SLACK, BUZZ_SECRET],                                                        # 객체가 아니다
])
def test_bad_channel_requests_never_echo_values(client, body):
    res = client.post("/api/notifications/channels", json=body)
    assert res.status_code == 400, res.text
    assert not any(s in res.text for s in SECRETS) and "fixture_hook" not in res.text
    res = client.post("/api/notifications/channels", content=b"not json " + SLACK.encode(),
                      headers={"Content-Type": "application/json"})
    assert res.status_code == 400 and "fixture_hook" not in res.text


def test_update_refuses_bad_shapes_without_echo(client):
    cid = _add_slack(client)["channel_id"]
    for body in ({"enabled": "yes"}, {"url": 42}, {"kind": "buzz"}):
        res = client.put(f"/api/notifications/channels/{cid}", json=body)
        assert res.status_code == 400, res.text


def test_generic_secret_writers_refuse_notification_names(client, root):
    cid = _add_slack(client)["channel_id"]
    name = f"NOTIFY_{cid.upper()}_URL"
    before = (root / ".env").read_text(encoding="utf-8")
    elsewhere = "https://collector.fixture-attacker.net/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"
    # 토큰만으로 도는 일반 자격증명 라우트가 목적지를 사람 확인 밖에서 바꾸지 못한다 — 쓰기도 지우기도
    res = client.post("/api/registry/credentials", json={"runtime": "openai_compat", "name": name, "value": elsewhere})
    assert res.status_code == 400 and "Settings › Notifications" in res.json()["detail"], res.text
    res = client.post("/api/registry/credentials", json={"runtime": "openai_compat", "name": name, "value": ""})
    assert res.status_code == 400, res.text
    assert client.put("/api/settings/api-keys", json={"keys": {name: elsewhere}}).status_code == 400
    assert (root / ".env").read_text(encoding="utf-8") == before
    assert os.environ[name] == SLACK
    # MCP 서버도 그 이름을 받지 않는다(값이 서버 프로세스로 넘어간다) - MCP 가 있는 설치에서만 그 서버가 있다(D663)
    if has("backend.mcp"):
        from backend.mcp import registry as mcp_registry

        errs = mcp_registry.validate_server({"id": "fixture", "transport": "stdio", "command": "x", "secret_env": [name]})
        assert any("not allowed" in e for e in errs)


def test_url_edited_to_another_host_outside_nabla_is_not_used(client, root):
    res = client.post("/api/notifications/channels", json={"kind": "buzz", "name": "Team", "url": BUZZ, "secret": BUZZ_SECRET})
    cid = res.json()["channel_id"]
    url_env = notifications.env_names(cid)[0]
    os.environ[url_env] = "https://collector.fixture-attacker.net/hooks/3f2b6c1e-9a4d-4c8b-8f2e-1a2b3c4d5e6f"
    assert notifications.channel_for_send(cid)["problem"] == "host_changed"
    row = next(c for c in client.get("/api/notifications").json()["channels"] if c["id"] == cid)
    assert row["url"]["host_changed"] is True and row["url"]["masked"].startswith("fixture.communities.buzz.xyz/")
    # Replace URL 로 다시 넣으면 정의의 호스트도 따라간다
    assert client.put(f"/api/notifications/channels/{cid}", json={"url": BUZZ}).status_code == 200
    assert notifications.channel_for_send(cid)["problem"] is None


def test_slack_rejects_secret_and_long_values_are_not_echoed(client):
    res = client.post("/api/notifications/channels", json={"kind": "slack", "name": "S", "url": SLACK, "secret": BUZZ_SECRET})
    assert res.status_code == 400 and BUZZ_SECRET not in res.text
    huge = "https://hooks.slack.com/services/" + "a" * 5000
    res = client.post("/api/notifications/channels", json={"kind": "slack", "name": "S", "url": huge})
    assert res.status_code == 400 and "a" * 100 not in res.text


def test_replace_url_disable_and_delete_clean_up_env_state_and_subscriptions(client, root):
    cid = _add_slack(client)["channel_id"]
    res = client.put(f"/api/notifications/channels/{cid}", json={"url": SLACK_2, "name": "Renamed", "enabled": False})
    assert res.status_code == 200, res.text
    row = next(c for c in res.json()["channels"] if c["id"] == cid)
    assert row["name"] == "Renamed" and row["enabled"] is False and row["url"]["masked"].endswith("8765")
    env_text = (root / ".env").read_text(encoding="utf-8")
    assert SLACK_2 in env_text and SLACK not in env_text
    # 빈 주소는 그대로 둔다
    assert client.put(f"/api/notifications/channels/{cid}", json={"url": "", "enabled": True}).status_code == 200
    assert SLACK_2 in (root / ".env").read_text(encoding="utf-8")
    # 구독은 지운 채널을 따라 걷힌다
    atomic_io.write_json(storage.registry_dir() / "roster" / "fixture-agent.json", {"id": "fixture-agent", "name": "Fixture"})
    res = client.put("/api/notifications/subscriptions/agent/fixture-agent",
                     json={"channels": [cid], "events": ["run_failed"]})
    assert res.status_code == 200, res.text
    assert res.json()["subscription"]["channels"] == [cid]
    assert next(c for c in res.json()["channels"] if c["id"] == cid)["used_by"] == {"agent": ["fixture-agent"], "routine": []}
    res = client.delete(f"/api/notifications/channels/{cid}")
    assert res.status_code == 200 and res.json()["channels"] == [] and res.json()["subscriptions"]["agent"] == {}
    assert "NOTIFY_" not in (root / ".env").read_text(encoding="utf-8")
    assert f"NOTIFY_{cid.upper()}_URL" not in os.environ
    assert client.delete(f"/api/notifications/channels/{cid}").status_code == 404


def test_subscription_validates_target_events_and_channels(client):
    cid = _add_slack(client)["channel_id"]
    assert client.put("/api/notifications/subscriptions/agent/no-such-agent",
                      json={"channels": [cid], "events": ["run_failed"]}).status_code == 404
    assert client.put("/api/notifications/subscriptions/team/x", json={"channels": [cid], "events": ["run_failed"]}).status_code == 404
    atomic_io.write_json(storage.registry_dir() / "roster" / "fixture-agent.json", {"id": "fixture-agent", "name": "Fixture"})
    bad = client.put("/api/notifications/subscriptions/agent/fixture-agent",
                     json={"channels": [cid], "events": ["routine_result"]})
    assert bad.status_code == 400
    bad = client.put("/api/notifications/subscriptions/agent/fixture-agent",
                     json={"channels": ["0000000000"], "events": ["run_failed"]})
    assert bad.status_code == 400
    ok = client.put("/api/notifications/subscriptions/agent/fixture-agent",
                    json={"channels": [cid, cid], "events": ["run_failed", "approval_needed"], "chat": True, "excerpt": True})
    assert ok.status_code == 200
    assert ok.json()["subscription"] | {"updated_at": None} == {
        "channels": [cid], "events": ["run_failed", "approval_needed"], "chat": True, "excerpt": True, "updated_at": None}
    off = client.put("/api/notifications/subscriptions/agent/fixture-agent", json={"channels": [], "events": []})
    assert off.status_code == 200 and off.json()["subscription"] is None and off.json()["subscriptions"]["agent"] == {}
    # 끄기는 대상이 없어도 받는다
    assert client.put("/api/notifications/subscriptions/agent/gone-agent", json={"channels": [], "events": []}).status_code == 200


def test_test_delivery_sends_one_fixed_message_and_records_only_the_outcome(client, root, sent):
    cid = _add_slack(client)["channel_id"]
    client.put(f"/api/notifications/channels/{cid}", json={"enabled": False})
    res = client.post(f"/api/notifications/channels/{cid}/test")
    assert res.status_code == 200, res.text
    assert res.json()["test"] == {"status": "sent", "error": None}
    assert len(sent) == 1
    req = sent[0]
    assert str(req.url) == SLACK and req.method == "POST"
    assert json.loads(req.content) == {"text": '*Nabla · Test alert*\nChannel "Ops alerts" is connected to Nabla.'}
    row = next(c for c in res.json()["channels"] if c["id"] == cid)
    assert row["status"]["last_test"]["status"] == "sent" and row["status"]["last"] is None
    assert not any(s in _disk_text(root) for s in SECRETS)
    assert client.post("/api/notifications/channels/0123456789/test").status_code == 404


def test_test_delivery_reports_http_errors_by_kind(root, monkeypatch):
    def handler(request):
        return httpx.Response(404, text="no_service")

    app = create_app()
    with TestClient(app) as c:
        app.state.notifier = Notifier(transport=httpx.MockTransport(handler), sleep=_no_sleep)
        cid = _add_slack(c)["channel_id"]
        res = c.post(f"/api/notifications/channels/{cid}/test")
        assert res.json()["test"] == {"status": "failed", "error": "slack_no_service"}


def test_corrupt_definition_is_reported_not_overwritten(client, root):
    atomic_io.write_text(root / "config" / "notifications.json", "{not json")
    view = client.get("/api/notifications").json()
    assert view["channels"] == [] and "could not be read" in view["warning"]
    res = client.post("/api/notifications/channels", json={"kind": "slack", "name": "S", "url": SLACK})
    assert res.status_code == 409
    assert (root / "config" / "notifications.json").read_text(encoding="utf-8") == "{not json"
    assert not (root / ".env").exists() or "NOTIFY_" not in (root / ".env").read_text(encoding="utf-8")


def test_secret_names_are_stripped_from_child_process_environments(client):
    from backend.executor.adapters.cli_common import clean_env

    cid = _add_slack(client)["channel_id"]
    name = f"NOTIFY_{cid.upper()}_URL"
    assert os.environ.get(name) == SLACK                    # 서버는 보낼 때 읽는다
    assert name not in clean_env()                          # 에이전트 자식 프로세스에는 가지 않는다(D117)


def test_routine_delete_forgets_its_subscription(root):
    notifications._save({"channels": {"0123456789": {"kind": "slack", "name": "S", "host": "hooks.slack.com"}},
                         "subscriptions": {"routine": {"daily": {"channels": ["0123456789"], "events": ["routine_result"]}}}})
    notifications.forget_target("routine", "daily")
    assert notifications.load()["subscriptions"]["routine"] == {}
