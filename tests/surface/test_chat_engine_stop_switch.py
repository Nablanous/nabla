"""채팅 엔진의 멈춤 스위치(D655 2)가 옆길로도 풀리지 않는다 - PR #663 보안 검토의 P2-1 을 시험으로 옮긴 것이다(2026-11-20).

사람이 엔진 연결 `chat-engine` 의 능력 `chat_engine` 을 끄거나 그 열쇠를 거두면 꺼진 채로 남아야 한다. 검토의 탐침은 승인 정책 `none` 에서 전역 토큰만으로
`PUT /api/connections/{id}`(능력 켜기)와 `POST /api/connections/{id}/key`(새 열쇠)가 둘 다 지나 엔진이 다시 열리는 것을 보였다. 이제 둘 다 승인 정책과 상관없이 브라우저
세션만이다(`tasks.SESSION_ONLY_CAPABILITIES` · `connection_keys.engine_bound`). 끄기 · 거두기는 누구든 된다(닿는 범위를 줄이는 쪽). 사람의 길 - `nabla engine setup`
(`chat_engine.setup`)과 데스크톱의 다시 열기(`POST /api/engine/setup`, 세션 · 루프백만) - 은 그대로 돈다. 판정은 쓰기와 같은 잠금 안이라 끼어든 저장도 시험한다.

`no_api_auth` 마커: 자동 Bearer 주입을 끈다. 토큰 · 세션은 요청마다 명시한다. 열쇠는 전부 시험 안에서 서버가 만든 것이다.
"""
from __future__ import annotations

import json

import pytest
from starlette.testclient import TestClient

from backend import approval_policy, atomic_io, audit, chat_engine, chat_engine_supervisor, cli, connection_keys, tasks
from backend import connection_capabilities as groups                # 연결 능력 표는 코어다(D663)
from backend.main import create_app
from conftest import TEST_API_TOKEN
from _chat_engine_world import world

pytestmark = pytest.mark.no_api_auth

CONN = chat_engine.CONNECTION_ID
LOCAL = {"base_url": "http://127.0.0.1:8100", "client": ("127.0.0.1", 50000)}
TOKEN = {"Authorization": "Bearer " + TEST_API_TOKEN}
FIELDS = ("kind", "service", "transport", "can", "allow", "auto_accept")


@pytest.fixture
def root(tmp_path, monkeypatch):
    return world(tmp_path, monkeypatch)


@pytest.fixture
def client(root):
    return TestClient(create_app(), **LOCAL)


def session(client) -> dict:
    """브라우저 세션 자격 - 진짜 로그인(`AuthStore.login`)으로 만든 쿠키만 싣는다. 토큰 머리는 없다."""
    store = client.app.state.api_auth
    status, raw = store.login(TEST_API_TOKEN, "pytest human")
    assert status == 200 and raw
    return {"Cookie": f"{store.cookie_name}={raw}"}


def policy(mode: str) -> None:
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})


def body_of(conn: dict, **can) -> dict:
    """저장된 문서 → PUT 본문(라우트가 받는 칸만). `can` 은 바꿀 능력이다."""
    body = {key: conn[key] for key in FIELDS if key in conn}
    body["can"] = {**body["can"], **can}
    return body


def engine_on() -> bool:
    conn = tasks.get_connection(CONN)
    return groups.capability_on(conn["can"], conn["kind"], chat_engine.CAPABILITY)


def switched_off(*, revoke: bool = True) -> None:
    """사람이 한 번 준비한 엔진 연결(`nabla engine setup`)을 끄고 그 열쇠를 거둔 판 - 탐침과 같은 처음 상태다."""
    chat_engine.setup()
    conn = tasks.get_connection(CONN)
    tasks.put_connection(CONN, {**conn, "can": {**conn["can"], chat_engine.CAPABILITY: False}})
    if revoke:
        connection_keys.revoke(CONN)


def store_bytes() -> bytes | None:
    path = connection_keys.store_path()
    return path.read_bytes() if path.exists() else None


# ── 연결 저장 라우트 ──────────────────────────────────────────────────────
@pytest.mark.parametrize("mode", ["none", "all"])
def test_a_token_cannot_turn_the_engine_back_on_through_the_connection_route(root, client, mode):
    """탐침의 첫 줄(`PUT=200 capability_on_after=True`) - 이제 정책과 상관없이 403 `needs: session` 이고 파일은 한 바이트도 바뀌지 않는다."""
    switched_off()
    path = tasks.connection_path(CONN)
    before = path.read_bytes()
    policy(mode)
    refused = client.put(f"/api/connections/{CONN}", headers=TOKEN, json=body_of(tasks.get_connection(CONN), chat_engine=True))
    assert refused.status_code == 403, refused.text
    assert refused.json()["needs"] == "session"
    if mode == "none":                                                    # 정책이 켜진 판은 `require_human` 이 먼저 닫는다(문장이 다르다)
        assert refused.json()["detail"] == tasks.CHAT_ENGINE_SESSION_ONLY
    assert path.read_bytes() == before and not engine_on()


@pytest.mark.parametrize("mode", ["none", "all"])
def test_a_token_cannot_create_a_connection_that_already_carries_the_engine(root, client, mode):
    """없는 연결을 `chat_engine` 이 켜진 채 만드는 것도 켜기다(`newly_enabled` 는 없는 문서를 꺼진 것으로 본다)."""
    policy(mode)
    can = {name: name == chat_engine.CAPABILITY for name in groups.CAPABILITIES}
    refused = client.put("/api/connections/engine-two", headers=TOKEN, json={"kind": "local", "service": "other", "can": can, "allow": {}})
    assert refused.status_code == 403 and refused.json()["needs"] == "session", refused.text
    assert tasks.get_connection("engine-two") is None


@pytest.mark.parametrize("mode", ["none", "all"])
def test_a_browser_session_turns_the_engine_back_on(root, client, mode):
    switched_off()
    policy(mode)
    reply = client.put(f"/api/connections/{CONN}", headers=session(client), json=body_of(tasks.get_connection(CONN), chat_engine=True))
    assert reply.status_code == 200, reply.text
    assert engine_on()


def test_a_token_can_still_turn_the_engine_off_and_edit_other_fields(root, client):
    """끄기는 누구든 된다(정책 `none` 의 토큰). 켜진 채 다른 칸을 고치는 저장도 켜기가 아니라 지난다."""
    chat_engine.setup()
    same = client.put(f"/api/connections/{CONN}", headers=TOKEN, json={**body_of(tasks.get_connection(CONN)), "service": "codex"})
    assert same.status_code == 200, same.text
    assert engine_on() and tasks.get_connection(CONN)["service"] == "codex"
    off = client.put(f"/api/connections/{CONN}", headers=TOKEN, json=body_of(tasks.get_connection(CONN), chat_engine=False))
    assert off.status_code == 200, off.text
    assert not engine_on()


def test_a_stale_token_save_cannot_turn_the_engine_back_on_after_a_session_turned_it_off(root, client, monkeypatch):
    """토큰의 저장이 엔진이 켜진 문서를 읽어 본문을 지은 뒤, 그 저장이 쓰기 전에 사람이 끈다. 판정이 쓰기와 같은 잠금 안이어야 그 낡은 본문이 다시 켜지 못한다.
    끼어드는 자리는 정규화(`tasks.normalize_connection`)의 직후다 - 먼저 읽은 문서로 재는 판정과 잠금 사이이고, 지금의 판정(잠금 안)보다 앞이다."""
    chat_engine.setup()
    stale = body_of(tasks.get_connection(CONN))
    assert stale["can"][chat_engine.CAPABILITY] is True
    off = {**stale, "can": {**stale["can"], chat_engine.CAPABILITY: False}}
    real = tasks.normalize_connection
    calls = []

    def interleave(conn_id, body, **kw):
        normalized = real(conn_id, body, **kw)
        calls.append(conn_id)
        if len(calls) == 1:              # 토큰의 저장이 아직 쓰기 전이다 - 그 사이 사람이 끈다(이 저장도 정규화를 지나 두 번째 호출이 된다)
            tasks.put_connection(conn_id, off)
        return normalized

    monkeypatch.setattr(tasks, "normalize_connection", interleave)
    refused = client.put(f"/api/connections/{CONN}", headers=TOKEN, json={**stale, "service": "codex"})
    assert calls == [CONN, CONN]                                           # 끼어들기가 실제로 일어났다(양성 대조)
    assert refused.status_code == 403, refused.text
    assert refused.json() == {"detail": tasks.CHAT_ENGINE_SESSION_ONLY, "needs": "session"}
    saved = tasks.get_connection(CONN)
    assert not engine_on() and saved["service"] == "other"                # 사람이 끈 그대로이고 토큰의 다른 칸도 쓰이지 않았다


def test_the_domain_save_not_from_a_session_refuses_and_writes_nothing(root, monkeypatch):
    """도메인의 문(`tasks.put_connection(session=False)`) - 꺼진 `chat_engine` 을 켜는 저장은 `SessionOnly` 이고 파일도 감사 줄도 없다. 세션(기본값)은 켠다."""
    switched_off(revoke=False)
    path = tasks.connection_path(CONN)
    before = path.read_bytes()
    recorded = []
    monkeypatch.setattr(audit, "record", lambda kind, *args, **kwargs: recorded.append(kind))
    on = body_of(tasks.get_connection(CONN), chat_engine=True)
    with pytest.raises(tasks.SessionOnly) as refused:
        tasks.put_connection(CONN, on, session=False)
    assert str(refused.value) == tasks.CHAT_ENGINE_SESSION_ONLY
    assert path.read_bytes() == before and recorded == []
    tasks.put_connection(CONN, on)
    assert engine_on() and recorded == ["connection_saved"]
    assert "chat_engine" in tasks.SESSION_ONLY_CAPABILITIES and tasks.SESSION_ONLY_HINTS["chat_engine"] == tasks.CHAT_ENGINE_SESSION_ONLY


# ── 열쇠 라우트 ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("mode", ["none", "all"])
def test_a_token_cannot_issue_a_new_engine_key_after_a_revoke(root, client, mode):
    """탐침의 둘째 줄(`KEY=200 key_returned=True`) - 거둔 엔진 연결의 열쇠를 토큰이 새로 내지 못한다. 꺼져 있든 켜져 있든 엔진 연결의 id 면 같다."""
    switched_off()
    before = store_bytes()
    policy(mode)
    for _ in ("switched off", "switched on"):
        refused = client.post(f"/api/connections/{CONN}/key", headers=TOKEN)
        assert refused.status_code == 403, refused.text
        assert refused.json()["needs"] == "session" and "key" not in refused.json()
        if mode == "none":
            assert refused.json()["detail"] == tasks.CHAT_ENGINE_KEY_SESSION_ONLY
        assert store_bytes() == before and connection_keys.status(CONN) is None
        conn = tasks.get_connection(CONN)
        tasks.put_connection(CONN, {**conn, "can": {**conn["can"], chat_engine.CAPABILITY: True}})       # 사람이 다시 켠 판도 열쇠는 사람의 몫이다


@pytest.mark.parametrize("mode", ["none", "all"])
def test_a_token_cannot_rotate_the_engine_key_and_the_old_key_still_works(root, client, mode):
    """회전의 답은 새 원문이다 - 토큰이 돌리면 엔진의 열쇠를 갖게 된다. 거절은 저장소를 건드리지 않는다(옛 열쇠가 그대로 산다)."""
    chat_engine.setup()
    key = connection_keys.read_key_file(chat_engine.key_file())
    before = store_bytes()
    policy(mode)
    refused = client.post(f"/api/connections/{CONN}/key/rotate", headers=TOKEN)
    assert refused.status_code == 403 and refused.json()["needs"] == "session" and "key" not in refused.json(), refused.text
    assert store_bytes() == before and connection_keys.verify(key)["id"] == CONN


@pytest.mark.parametrize("mode", ["none", "all"])
def test_a_browser_session_issues_and_rotates_the_engine_key(root, client, mode):
    switched_off()
    policy(mode)
    human = session(client)
    issued = client.post(f"/api/connections/{CONN}/key", headers=human)
    assert issued.status_code == 200 and issued.headers["cache-control"] == "no-store", issued.text
    first = issued.json()["key"]
    assert connection_keys.verify(first)["id"] == CONN
    rotated = client.post(f"/api/connections/{CONN}/key/rotate", headers=human)
    assert rotated.status_code == 200, rotated.text
    assert connection_keys.verify(first) is None and connection_keys.verify(rotated.json()["key"])["id"] == CONN


@pytest.mark.parametrize("mode", ["none", "all"])
def test_a_token_can_still_revoke_the_engine_key(root, client, mode):
    """거두기는 연결 철회처럼 거절이라 누구든 된다(`require_human` 이 없다)."""
    chat_engine.setup()
    key = connection_keys.read_key_file(chat_engine.key_file())
    policy(mode)
    revoked = client.delete(f"/api/connections/{CONN}/key", headers=TOKEN)
    assert revoked.status_code == 200 and revoked.json() == {"connection": CONN, "revoked": True}, revoked.text
    assert connection_keys.verify(key) is None


def test_other_connections_keep_the_token_route_and_a_hand_edited_engine_flag_does_not(root, client):
    """엔진에 묶이지 않은 연결의 열쇠는 지금처럼 토큰으로도 낸다(정책 `none`). 엔진 연결이 아닌 id 라도 문서가 `chat_engine` 을 켜 두었으면 - 종류가 켤 수 없는
    손으로 고친 파일이라도 - 엄한 쪽으로 세션만이다."""
    tasks.put_connection("conn-a", {"kind": "local", "service": "claude", "can": {}, "allow": {"agents": ["codex"]}})
    plain = client.post("/api/connections/conn-a/key", headers=TOKEN)
    assert plain.status_code == 200 and plain.json()["key"], plain.text
    tasks.put_connection("conn-b", {"kind": "service", "service": "claude", "can": {}, "allow": {"agents": ["codex"]}})
    path = tasks.connection_path("conn-b")
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["can"] = {**doc["can"], chat_engine.CAPABILITY: True}
    atomic_io.write_json(path, doc)
    refused = client.post("/api/connections/conn-b/key", headers=TOKEN)
    assert refused.status_code == 403 and refused.json() == {"detail": tasks.CHAT_ENGINE_BOUND_KEY_SESSION_ONLY, "needs": "session"}
    assert connection_keys.engine_bound(CONN, None) and not connection_keys.engine_bound("conn-a", tasks.get_connection("conn-a"))


def test_the_key_decision_reads_the_connection_inside_the_key_lock(root, client, monkeypatch):
    """판정은 쓰기와 같은 잠금(`connection_keys._exclusive`) 안에서 다시 읽은 문서로 한다. 토큰의 발급이 잠금을 잡은 바로 그때 사람이 그 연결에 엔진을 켰다면
    (끼어들기), 잠금 밖에서 먼저 읽은 문서라면 지났을 발급이 거절된다."""
    tasks.put_connection("conn-a", {"kind": "local", "service": "claude", "can": {}, "allow": {}})
    real = connection_keys._exclusive
    entered = []

    def interleave():
        manager = real()
        path = manager.__enter__()
        entered.append(path)
        if len(entered) == 1:                                           # 잠금 안, 판정 전 - 사람의 세션이 엔진을 켠다(연결 저장은 다른 잠금이다)
            conn = tasks.get_connection("conn-a")
            tasks.put_connection("conn-a", {**body_of(conn), "can": {**conn["can"], chat_engine.CAPABILITY: True}})

        class Held:
            def __enter__(self):
                return path

            def __exit__(self, *exc):
                return manager.__exit__(*exc)

        return Held()

    monkeypatch.setattr(connection_keys, "_exclusive", interleave)
    refused = client.post("/api/connections/conn-a/key", headers=TOKEN)
    assert len(entered) == 1                                               # 끼어들기가 실제로 일어났다(양성 대조)
    assert refused.status_code == 403 and refused.json() == {"detail": tasks.CHAT_ENGINE_BOUND_KEY_SESSION_ONLY, "needs": "session"}, refused.text
    assert connection_keys.status("conn-a") is None


def test_the_domain_issue_and_rotate_not_from_a_session_refuse_and_write_nothing(root, monkeypatch):
    """도메인의 문(`connection_keys.issue` · `rotate` 의 `session=False`) - `SessionOnly` 이고 저장소도 감사 줄도 그대로다. 기본값(참)은 사람의 길이다."""
    chat_engine.setup()
    before = store_bytes()
    recorded = []
    monkeypatch.setattr(audit, "record", lambda kind, *args, **kwargs: recorded.append(kind))
    with pytest.raises(tasks.SessionOnly):
        connection_keys.rotate(CONN, session=False)
    connection_keys.revoke(CONN)
    after_revoke = store_bytes()
    with pytest.raises(tasks.SessionOnly):
        connection_keys.issue(CONN, session=False)
    assert before != after_revoke and store_bytes() == after_revoke and recorded == ["connection_key_revoked"]
    assert connection_keys.issue(CONN)["key"] and recorded[-1] == "connection_key_issued"


# ── 사람의 길은 그대로 ────────────────────────────────────────────────────
def test_the_cli_setup_still_reopens_a_switched_off_engine(root, capsys):
    """`nabla engine setup` 은 데이터 뿌리의 파일을 쓰는 사람의 길이라(기본값 세션) 끈 능력을 다시 켜고 거둔 열쇠를 새로 낸다."""
    switched_off()
    code = cli.main(["engine", "setup"])
    err = capsys.readouterr().err
    assert code == 0, err
    assert engine_on() and connection_keys.verify(connection_keys.read_key_file(chat_engine.key_file()))["id"] == CONN


def test_the_supervisors_setup_without_repair_still_refuses_a_switched_off_engine(root):
    """감독(`setup(repair=False)`)은 사람이 끈 것을 넓히지 않는다 - 이 변경과 상관없이 그대로다. 없는 연결과 그 첫 열쇠는 짓는다."""
    made = chat_engine.setup(repair=False)
    assert "connection" in made["changed"] and "key" in made["changed"]
    switched_off()
    with pytest.raises(chat_engine.EngineError) as refused:
        chat_engine.setup(repair=False)
    assert refused.value.code == "engine_disabled" and not engine_on()


def test_the_desktop_reopen_route_still_reopens_from_a_browser_session(root, client, monkeypatch):
    """데스크톱의 다시 열기(`POST /api/engine/setup`)는 세션 · 루프백의 사람 길이다 - 능력을 다시 켜고 열쇠를 새로 낸다. 관리 모드의 감독은 상태만 흉내 낸다."""
    switched_off()
    monkeypatch.setattr(chat_engine_supervisor, "view", lambda: {"state": "refused", "code": "engine_disabled"})
    monkeypatch.setattr(chat_engine_supervisor, "current", lambda: None)
    refused = client.post("/api/engine/setup", headers=TOKEN, json={"repair": True})
    assert refused.status_code == 403 and refused.json()["needs"] == "session"
    assert not engine_on()
    reply = client.post("/api/engine/setup", headers=session(client), json={"repair": True})
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"ok": True, "repaired": True, "changed": ["capability", "key"], "restarted": False}
    assert engine_on() and connection_keys.verify(connection_keys.read_key_file(chat_engine.key_file()))["id"] == CONN
