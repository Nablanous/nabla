"""`check_inbox(wait_secs)` 의 깨우기(D741) — 기다리는 동안 새 메일이 오면 바닥 주기를 기다리지 않고 곧바로 돌아오고, 메일함은 깨웠을 때와 바닥 주기에만
다시 읽는다(자격 · 연결은 틱마다 그대로 다시 잰다). 깨움을 놓친 메일(다른 프로세스가 쓴 메일)은 바닥 주기가 건진다.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import threading
import time
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from _paths import REPO_ROOT
from backend import connection_keys, network_api, network_mail, tasks
from backend.main import create_app

pytestmark = pytest.mark.no_api_auth


@pytest.fixture
def hub(tmp_path, monkeypatch):
    root = tmp_path / "data"
    root.mkdir()
    shutil.copytree(REPO_ROOT / "registry", root / "registry")
    monkeypatch.setenv("NABLA_ROOT", str(root))
    monkeypatch.setenv("NABLA_MOCK", "1")
    monkeypatch.setenv("NABLA_LOAD_GATE", "off")
    for cid in ("alpha", "beta"):
        tasks.put_connection(cid, {"kind": "personal", "service": "grok-bot", "can": {"messages": True}, "allow": {"max_permission": "plan"}})
    reads: list[float] = []
    real = network_mail.take_inbox
    monkeypatch.setattr(network_mail, "take_inbox", lambda *a, **kw: (reads.append(time.monotonic()), real(*a, **kw))[1])
    token = {"Authorization": "Bearer " + os.environ["NABLA_API_TOKEN"]}
    with TestClient(create_app()) as client:
        key = client.post("/api/connections/beta/key", headers=token).json()["key"]
        yield SimpleNamespace(client=client, key=key, reads=reads)


def wait_inbox(hub, seconds):
    started = time.monotonic()
    res = hub.client.post("/api/connections/beta/network/inbox", headers={connection_keys.HEADER: hub.key}, json={"wait_secs": seconds})
    assert res.status_code == 200, res.text
    return res.json(), time.monotonic() - started


def send_later(delay, text="Ping"):
    def go():
        time.sleep(delay)
        network_mail.send(tasks.get_connection("alpha"), {"to": "pa:beta", "message": text, "request_id": "late-1"})
    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    return thread


def test_a_waiting_inbox_wakes_as_soon_as_mail_arrives(hub, monkeypatch):
    monkeypatch.setattr(network_api, "READ_FLOOR_SECONDS", 60.0)                     # 바닥 주기로는 오지 않는다 - 깨움만이 돌려준다
    thread = send_later(0.3)
    box, took = wait_inbox(hub, 20)
    thread.join(timeout=5)
    assert [m["text"] for m in box["messages"]] == ["Ping"]
    assert took < 10, took                                                           # 20초 기다림 · 60초 바닥 주기 - 깨움이 없었다면 20초다
    assert len(hub.reads) == 2                                                       # 첫 읽기와 깨운 뒤의 한 번
    assert network_mail._WAITERS == {}                                               # 기다림이 끝나면 깨움을 뗀다


def test_mail_that_rang_no_bell_is_still_picked_up_on_the_floor(hub, monkeypatch):
    monkeypatch.setattr(network_api, "READ_FLOOR_SECONDS", 0.2)
    monkeypatch.setattr(network_mail, "ring", lambda conn_id: None)                  # 다른 프로세스가 쓴 메일 - 이 프로세스의 깨움은 울리지 않는다
    thread = send_later(0.3, "From elsewhere")
    box, took = wait_inbox(hub, 20)
    thread.join(timeout=5)
    assert [m["text"] for m in box["messages"]] == ["From elsewhere"] and took < 10, took


def test_an_idle_wait_does_not_reread_the_box_every_tick(hub, monkeypatch):
    monkeypatch.setattr(network_api, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(network_api, "READ_FLOOR_SECONDS", 30.0)
    # 이 라우트의 시계만 대기한 만큼 전진시킨다. 실제 연결 검사와 디스크 읽기에 걸린 시간은 틱을 줄이지 않는다.
    ticks: list[float] = []
    clock = SimpleNamespace(time=lambda: sum(ticks))

    async def idle_tick(wait, timeout):
        wait.close()  # 메일이 없어 event.wait()가 매번 시간 초과하는 경우다.
        ticks.append(timeout)
        assert len(ticks) <= 20
        raise asyncio.TimeoutError

    monkeypatch.setattr(network_api, "asyncio", SimpleNamespace(
        get_running_loop=lambda: clock, wait_for=idle_tick, TimeoutError=asyncio.TimeoutError, to_thread=asyncio.to_thread,
    ))
    checks: set[int] = set()
    real = network_mail.connection
    monkeypatch.setattr(network_mail, "connection", lambda cid: (checks.add(len(ticks)), real(cid))[1])
    box, _ = wait_inbox(hub, 1)
    assert box["messages"] == []
    assert ticks == pytest.approx([0.05] * 20)
    assert len(hub.reads) == 1
    assert checks == set(range(21))                                                  # 첫 읽기와 매 틱에 연결을 확인한다
