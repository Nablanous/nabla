"""Settings › Connections 의 서버 경계 — 새 경로 없이 넓힌 기존 라우트 넷(Lab 입구 대장을 건드리지 않으려고 — `settings_connect` 머리말).

- `GET /api/settings/api-keys` 가 키링 출처(`keyring`)와 `secure_storage` 를 싣는다. 키링의 키는 마스킹 꼬리도 없다.
- `PUT /api/settings/api-keys` 의 `store: "keyring"` 갈래 — 새 키는 OS 키링에만 가고 같은 이름의 `.env` 줄은 지운다. 키 넣기는 브라우저 세션만
  (승인 정책 Off 여도 — API 토큰 · tailnet 은 못 넣는다), 빈 값(끊기)은 `require_human` 이다. 키링을 쓸 수 없으면 503 이고 아무것도 바뀌지 않는다.
  `store` 를 빼면 옛 갈래(`.env`) 그대로다.
- `GET /api/connections` 의 `remote_mcp` — 사람이 설정한 원격 MCP 주소(#205 의 OAuth 설정)가 게이트웨이의 공개 이름일 때만, 그 파일의 다른 칸은 싣지 않는다.
- `GET /api/agent-catalog` 의 `logins` — 공식 로그인 명령(고정 표)과 장치 코드 길(글로만).

값은 어떤 응답 · 감사 기록 · 데이터 뿌리의 파일에도 없다. 키링은 메모리 가짜(`tests/_fake_app_secrets.py` — MK2 처럼 `_provider` 잠금 밖의
쓰기를 거절한다)이고 데이터 뿌리 · `.env` 는 tmp 다. 끝의 계약 시험은 실제 MK2 모듈(`backend.app_secrets`)을 부르되 키링은 conftest 의 봉인
(`_hermetic_keyring`, 메모리)이다 — 실제 OS 키링 · 실제 계정 · 실모델은 부르지 않는다.
"""
from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import sys
import threading
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from _fake_app_secrets import FakeAppSecrets
from backend import agent_catalog, api_keys, approval_policy, atomic_io, audit, env, provider_keys, settings_api, settings_connect, tasks
from backend.agent_installers import LOGIN_COMMANDS
from backend.main import create_app
from _optional import needs

pytestmark = pytest.mark.no_api_auth

TOKEN = "nabla-test-api-token-0123456789abcdefghijklm"
BEARER = {"Authorization": "Bearer " + TOKEN}
SECRET = "sk-ant-TEST-ONLY-not-a-real-key-4d1e"
OLD_PLAIN = "sk-old-plaintext-TEST-ONLY-93ab"
SLOTS = [
    {"env": "ANTHROPIC_API_KEY", "label": "Anthropic", "purpose": None, "docs_url": "https://console.anthropic.com/settings/keys",
     "models": ["claude-api"], "provider": "anthropic"},
    {"env": "OPENAI_API_KEY", "label": "OpenAI", "purpose": None, "docs_url": "https://platform.openai.com/api-keys",
     "models": ["openai-api"], "provider": "openai"},
    {"env": "AA_API_KEY", "label": "Artificial Analysis", "purpose": "Model metrics for the Benchmarks tab", "docs_url": "https://artificialanalysis.ai/",
     "models": []},
]
NAMES = [s["env"] for s in SLOTS]
# 시험이 `.env` · 다시 띄우기(`restart`)로 이 프로세스 환경에 올리는 다른 이름 — 끝나면 치운다
OTHER_NAMES = ["UNRELATED_SETTING", "FOO", "openai_api_key", "TRACKER_TOKEN"]
URL = "/api/settings/api-keys"
REAL_SLOTS = api_keys.slots          # 픽스처가 바꾸기 전의 것 — MCP 등록표에서 열쇠 구멍을 파생하는 시험이 쓴다


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    secrets = FakeAppSecrets()
    monkeypatch.setattr(provider_keys, "_module", lambda: secrets)
    monkeypatch.setattr(provider_keys, "_SUPPLIED", set())
    monkeypatch.setattr(api_keys, "slots", lambda: [dict(s, models=list(s["models"])) for s in SLOTS])
    monkeypatch.setattr(api_keys, "env_path", lambda: tmp_path / ".env")
    monkeypatch.setattr(env, "_NABLA_NAMES", set(env._NABLA_NAMES))
    for name in NAMES + OTHER_NAMES:
        monkeypatch.delenv(name, raising=False)
    with TestClient(create_app()) as client:
        yield SimpleNamespace(root=tmp_path, secrets=secrets, client=client, dotenv=tmp_path / ".env")
    for name in NAMES + OTHER_NAMES:
        os.environ.pop(name, None)


def restart(monkeypatch, root):
    """서버를 다시 띄운 것처럼 — 이 프로세스의 키 · 출처 기억을 비우고 `env.load_env` 를 다시 돈다(셸 > `.env` > 키링)."""
    for name in NAMES + OTHER_NAMES:
        os.environ.pop(name, None)
    provider_keys._SUPPLIED.clear()
    monkeypatch.setattr(env, "_loaded", False)
    env.load_env(root)


def disconnect(client, name):
    return client.put(URL, json=secure(name, ""), headers=BEARER)


def login(client):
    assert client.post("/api/auth/login", json={"token": TOKEN}).status_code == 200


def policy(mode):
    atomic_io.write_json(approval_policy.path(), {**approval_policy.DEFAULT, "mode": mode})


def secure(name, value, **extra):
    return {"keys": {name: value}, "store": "keyring", **extra}


def audit_rows(root):
    audit.flush()
    rows = []
    for path in sorted((root / "audit").glob("*.jsonl")):
        rows += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows


def everything_written(root) -> str:
    """데이터 뿌리 아래의 모든 파일 글(값이 새지 않았는지 훑는다) — `.env` 는 뺀다(옛 자리라 시험이 손으로 심는다)."""
    return "\n".join(p.read_bytes().decode("utf-8", "replace") for p in root.rglob("*") if p.is_file() and p.name != ".env")


def row(rows, name):
    return next(r for r in rows if r["env"] == name)


# ── 읽기 ─────────────────────────────────────────────────────────────────

def test_the_key_list_names_each_source_and_the_keyring_state(world):
    world.secrets.plant("_provider", "api-keys", "env.anthropic_api_key", SECRET)
    world.dotenv.write_text(f"OPENAI_API_KEY={OLD_PLAIN}\n", encoding="utf-8")
    os.environ["OPENAI_API_KEY"] = OLD_PLAIN
    res = world.client.get(URL, headers=BEARER)
    assert res.status_code == 200 and SECRET not in res.text and OLD_PLAIN not in res.text
    body = res.json()
    assert body["secure_storage"] == {"available": True, "backend": "hermetic", "reason": None}
    anthropic, openai, aa = (row(body["keys"], n) for n in NAMES)
    assert (anthropic["source"], anthropic["configured"], anthropic["masked"], anthropic["shadowed"]) == ("keyring", True, None, False)
    assert (openai["source"], openai["configured"]) == ("file", True) and openai["masked"].endswith(OLD_PLAIN[-4:])   # 옛 출처는 예전 그대로
    assert (aa["source"], aa["configured"]) == (None, False)
    assert anthropic["provider"] == "anthropic"


def test_the_list_says_when_the_shell_hides_a_stored_key(world):
    world.secrets.plant("_provider", "api-keys", "env.anthropic_api_key", SECRET)
    os.environ["ANTHROPIC_API_KEY"] = "set-in-the-users-shell"
    anthropic = row(world.client.get(URL, headers=BEARER).json()["keys"], "ANTHROPIC_API_KEY")
    assert (anthropic["source"], anthropic["shadowed"], anthropic["masked"]) == ("keyring", True, None)


def test_the_keyring_state_is_reported_when_it_cannot_be_used(world, monkeypatch):
    monkeypatch.setattr(provider_keys, "_module", lambda: None)
    assert world.client.get(URL, headers=BEARER).json()["secure_storage"] == {
        "available": False, "backend": None, "reason": provider_keys.NOT_READY}


# ── 키 넣기 ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", ["none", "auto", "all"])
def test_saving_a_key_needs_a_browser_session_in_every_policy_mode(world, mode):
    login(world.client)
    policy(mode)
    res = world.client.put(URL, json=secure("ANTHROPIC_API_KEY", SECRET), headers=BEARER)
    assert res.status_code == 403 and res.json() == {"detail": settings_api.CONNECT_SESSION_NEEDED, "needs": "session"}
    assert world.secrets.entries == {} and os.environ.get("ANTHROPIC_API_KEY") is None


def test_saving_moves_the_key_into_the_keyring_and_drops_the_dotenv_copy(world):
    world.dotenv.write_text(f"# keep me\nOPENAI_API_KEY={OLD_PLAIN}\nUNRELATED_SETTING=1\n", encoding="utf-8")
    login(world.client)
    res = world.client.put(URL, json=secure("OPENAI_API_KEY", f"  {SECRET}  "))
    assert res.status_code == 200, res.text
    assert SECRET not in res.text and OLD_PLAIN not in res.text and res.headers["cache-control"] == "no-store"
    assert world.secrets.get("_provider", "api-keys", "env.openai_api_key") == SECRET          # 앞뒤 공백은 걷는다
    assert world.dotenv.read_text(encoding="utf-8") == "# keep me\nUNRELATED_SETTING=1\n"
    assert os.environ["OPENAI_API_KEY"] == SECRET and env.is_nabla_env("OPENAI_API_KEY")
    openai = row(res.json()["keys"], "OPENAI_API_KEY")
    assert (openai["source"], openai["configured"], openai["masked"]) == ("keyring", True, None)
    assert res.json()["changed"] == ["OPENAI_API_KEY"]
    assert ("api_key_saved", "API key saved in secure storage: OPENAI_API_KEY") in [(r["kind"], r["summary"]) for r in audit_rows(world.root)]
    assert SECRET not in everything_written(world.root) and OLD_PLAIN not in everything_written(world.root)


def test_a_dotenv_copy_that_cannot_be_removed_is_reported_after_the_save(world, monkeypatch):
    """키링에는 들어갔는데 `.env` 의 옛 줄을 못 지웠다 — 넣기는 감사에 남고 이 프로세스는 새 키를 쓰며, 409 가 손으로 지울 줄을 알린다
    (그대로 두면 다음 기동에 옛 값이 먼저 올라온다)."""
    from backend import credentials

    world.dotenv.write_text(f"OPENAI_API_KEY={OLD_PLAIN}\n", encoding="utf-8")
    os.environ["OPENAI_API_KEY"] = OLD_PLAIN

    def locked(*_args, **_kwargs):
        raise PermissionError("the .env file is locked")
    monkeypatch.setattr(credentials, "edit_dotenv", locked)
    login(world.client)
    res = world.client.put(URL, json=secure("OPENAI_API_KEY", SECRET))
    assert res.status_code == 409 and res.json() == {"detail": settings_connect.OLD_COPY_LEFT, "code": "old_copy_left"}
    assert SECRET not in res.text and OLD_PLAIN not in res.text and res.headers["cache-control"] == "no-store"
    assert world.secrets.get("_provider", "api-keys", "env.openai_api_key") == SECRET
    assert os.environ["OPENAI_API_KEY"] == SECRET
    assert world.dotenv.read_text(encoding="utf-8") == f"OPENAI_API_KEY={OLD_PLAIN}\n"
    assert ("api_key_saved", "API key saved in secure storage: OPENAI_API_KEY") in [(r["kind"], r["summary"]) for r in audit_rows(world.root)]
    assert SECRET not in everything_written(world.root)
    # 목록은 남은 옛 줄을 말하고, 꼬리는 그 옛 줄의 것뿐이다 — 키링에서 온 새 값은 어떤 조각도 내지 않는다
    openai = row(world.client.get(URL, headers=BEARER).json()["keys"], "OPENAI_API_KEY")
    assert openai["source"] == "file" and openai["masked"].endswith(OLD_PLAIN[-4:]) and SECRET[-4:] not in openai["masked"]


@pytest.mark.parametrize("value", [SECRET + "\nPATH=/evil", SECRET + "\u2028PATH=/evil", "two words", "x" * 9000, "a\x00b"])
def test_a_refused_value_is_never_echoed(world, value):
    login(world.client)
    res = world.client.put(URL, json=secure("ANTHROPIC_API_KEY", value))
    assert res.status_code == 400 and res.json() == {"detail": settings_connect.BAD_VALUE}
    assert SECRET not in res.text and "evil" not in res.text and world.secrets.entries == {}


def test_one_key_at_a_time_and_only_the_keyring_store(world):
    login(world.client)
    two = world.client.put(URL, json={"keys": {"ANTHROPIC_API_KEY": SECRET, "OPENAI_API_KEY": SECRET}, "store": "keyring"})
    assert two.status_code == 400 and two.json() == {"detail": settings_connect.ONE_AT_A_TIME} and SECRET not in two.text
    other = world.client.put(URL, json=secure("ANTHROPIC_API_KEY", SECRET, store="dotenv"))
    assert other.status_code == 400 and other.json() == {"detail": settings_connect.BAD_STORE}
    assert world.secrets.entries == {} and not world.dotenv.exists()


@pytest.mark.parametrize("name", ["NOT_A_SLOT_KEY", "PATH", "NABLA_API_TOKEN", "NOTIFY_OPS_URL", "anthropic_api_key"])
def test_only_known_slots_can_be_written(world, name):
    before = os.environ.get(name)
    login(world.client)
    res = world.client.put(URL, json=secure(name, SECRET))
    assert res.status_code == 404 and res.json() == {"detail": settings_connect.NOT_A_SLOT}
    assert world.secrets.entries == {} and os.environ.get(name) == before


@pytest.mark.parametrize("ready", ["missing", "no_scope", "broken"])
def test_without_secure_storage_nothing_is_written_anywhere(world, monkeypatch, ready):
    world.dotenv.write_text(f"OPENAI_API_KEY={OLD_PLAIN}\n", encoding="utf-8")
    if ready == "missing":
        monkeypatch.setattr(provider_keys, "_module", lambda: None)
    elif ready == "no_scope":
        monkeypatch.setattr(provider_keys, "_module", lambda: FakeAppSecrets(provider_scope=False))
    else:
        world.secrets.broken = True
    login(world.client)
    res = world.client.put(URL, json=secure("OPENAI_API_KEY", SECRET))
    assert res.status_code == 503 and SECRET not in res.text
    assert res.json()["detail"] in {provider_keys.NOT_READY, FakeAppSecrets.UNAVAILABLE_MESSAGE}
    assert world.dotenv.read_text(encoding="utf-8") == f"OPENAI_API_KEY={OLD_PLAIN}\n"      # 옛 줄도 그대로 — 옮기지 못했다
    assert os.environ.get("OPENAI_API_KEY") is None


def test_a_busy_keyring_is_a_conflict_not_a_crash(world):
    world.secrets.busy = True
    login(world.client)
    res = world.client.put(URL, json=secure("OPENAI_API_KEY", SECRET))
    assert res.status_code == 409 and res.json()["detail"] == provider_keys.BUSY


def test_a_write_outside_the_lock_is_never_reported_as_unavailable(world, monkeypatch):
    """잠금 밖의 쓰기(`LockNotHeld`)는 결함이다 — 503 "Secure storage is not available" 로 답하지 않는다(#219 에서는 그렇게 가려졌다). 잠금을 잡지 않는
    판을 흉내 내려고 가짜의 잠금을 아무것도 쥐지 않는 것으로 바꾼다 — 예외가 그대로 서버 오류로 나가고 아무것도 바뀌지 않는다."""
    monkeypatch.setattr(world.secrets, "lock", lambda *_args, **_kwargs: contextlib.nullcontext())
    login(world.client)
    with pytest.raises(world.secrets.LockNotHeld):
        world.client.put(URL, json=secure("OPENAI_API_KEY", SECRET))
    assert world.secrets.entries == {} and os.environ.get("OPENAI_API_KEY") is None
    assert "api_key_saved" not in [r["kind"] for r in audit_rows(world.root)]


def test_without_store_the_old_route_still_writes_the_dotenv(world):
    """옛 호출자(설치본 업데이트 스모크)를 위한 갈래는 그대로다 — Settings 화면만 키링 갈래로 옮겼다."""
    res = world.client.put(URL, json={"keys": {"OPENAI_API_KEY": "legacy-caller-value"}}, headers=BEARER)
    assert res.status_code == 200 and world.dotenv.read_text(encoding="utf-8") == "OPENAI_API_KEY=legacy-caller-value\n"
    assert world.secrets.entries == {}


# ── 끊기 ─────────────────────────────────────────────────────────────────

def test_disconnect_removes_every_copy_and_is_idempotent(world):
    world.secrets.plant("_provider", "api-keys", "env.anthropic_api_key", SECRET)
    world.dotenv.write_text(f"ANTHROPIC_API_KEY={OLD_PLAIN}\nUNRELATED_SETTING=1\n", encoding="utf-8")
    os.environ["ANTHROPIC_API_KEY"] = OLD_PLAIN
    res = world.client.put(URL, json=secure("ANTHROPIC_API_KEY", ""), headers=BEARER)
    assert res.status_code == 200 and res.json()["changed"] == ["ANTHROPIC_API_KEY"]
    assert world.secrets.entries == {}
    assert world.dotenv.read_text(encoding="utf-8") == "UNRELATED_SETTING=1\n"
    assert os.environ.get("ANTHROPIC_API_KEY") is None
    assert row(res.json()["keys"], "ANTHROPIC_API_KEY")["configured"] is False
    again = world.client.put(URL, json=secure("ANTHROPIC_API_KEY", None), headers=BEARER)
    assert again.status_code == 200 and again.json()["changed"] == []
    assert [r["kind"] for r in audit_rows(world.root)].count("api_key_removed") == 1


@pytest.mark.parametrize("mode", ["auto", "all"])
def test_disconnect_follows_the_approval_policy(world, mode):
    world.secrets.plant("_provider", "api-keys", "env.anthropic_api_key", SECRET)
    login(world.client)
    policy(mode)
    token = world.client.put(URL, json=secure("ANTHROPIC_API_KEY", ""), headers=BEARER)
    assert token.status_code == 403 and token.json()["needs"] == "session"
    assert world.secrets.entries != {}
    session = world.client.put(URL, json=secure("ANTHROPIC_API_KEY", ""))
    assert session.status_code == 200 and world.secrets.entries == {}


def test_a_shell_key_is_not_disconnected_here(world):
    os.environ["ANTHROPIC_API_KEY"] = "set-in-the-users-shell"
    res = world.client.put(URL, json=secure("ANTHROPIC_API_KEY", ""), headers=BEARER)
    assert res.status_code == 409 and res.json()["detail"] == settings_connect.SHELL_ONLY
    assert os.environ["ANTHROPIC_API_KEY"] == "set-in-the-users-shell"


@pytest.mark.parametrize("break_it, status, detail", [
    (lambda s: setattr(s, "busy", True), 409, provider_keys.BUSY),
    (lambda s: setattr(s, "broken", True), 503, FakeAppSecrets.UNAVAILABLE_MESSAGE),
    (lambda s: s.busy_ops.add("lock"), 409, provider_keys.BUSY),
    (lambda s: setattr(s, "sticky", True), 503, provider_keys.NOT_REMOVED),
], ids=["busy", "unavailable", "busy-lock", "delete-did-not-stick"])
def test_a_keyring_outage_during_disconnect_changes_nothing_and_a_retry_finishes(world, monkeypatch, break_it, status, detail):
    """키링을 읽거나 지울 수 없으면 끊었다고 하지 않는다(#219 검토 P1) — 예전에는 목록 읽기의 실패를 "키링에 없음" 으로 읽어 이 프로세스의 사본만 치우고
    성공이라 했고, 다음 기동의 `hydrate` 가 키를 되살렸다. 지금은 아무것도 바꾸지 않고 503 · 409 이며, 키링이 돌아오면 다시 누르는 것으로 끝난다."""
    login(world.client)
    assert world.client.put(URL, json=secure("ANTHROPIC_API_KEY", SECRET)).status_code == 200
    break_it(world.secrets)
    res = disconnect(world.client, "ANTHROPIC_API_KEY")
    assert res.status_code == status and res.json()["detail"] == detail and SECRET not in res.text
    assert len(world.secrets.entries) == 1                                     # 키링의 칸 그대로
    assert os.environ["ANTHROPIC_API_KEY"] == SECRET and "ANTHROPIC_API_KEY" in provider_keys.supplied()
    assert "api_key_removed" not in [r["kind"] for r in audit_rows(world.root)]
    world.secrets.busy = world.secrets.broken = world.secrets.sticky = False
    world.secrets.busy_ops.clear()
    again = disconnect(world.client, "ANTHROPIC_API_KEY")
    assert again.status_code == 200 and again.json()["changed"] == ["ANTHROPIC_API_KEY"]   # 셸의 키(`SHELL_ONLY`)로 잘못 읽지 않는다
    assert world.secrets.entries == {} and os.environ.get("ANTHROPIC_API_KEY") is None
    restart(monkeypatch, world.root)
    assert os.environ.get("ANTHROPIC_API_KEY") is None                         # 다음 기동에도 되살아나지 않는다


def test_a_disconnect_whose_check_cannot_read_the_keyring_is_not_a_success(world):
    """지우기는 됐는데 다시 읽어 확인하지 못했다 — 확인 없이 끊었다고 하지 않는다. 사본과 출처 기억이 남아 있어 다시 누르면 끝난다."""
    login(world.client)
    world.client.put(URL, json=secure("ANTHROPIC_API_KEY", SECRET))
    world.secrets.fail_ops.add("get")
    res = disconnect(world.client, "ANTHROPIC_API_KEY")
    assert res.status_code == 503 and res.json()["detail"] == FakeAppSecrets.UNAVAILABLE_MESSAGE
    assert os.environ["ANTHROPIC_API_KEY"] == SECRET and "ANTHROPIC_API_KEY" in provider_keys.supplied()
    world.secrets.fail_ops.clear()
    again = disconnect(world.client, "ANTHROPIC_API_KEY")
    assert again.status_code == 200 and again.json()["changed"] == ["ANTHROPIC_API_KEY"]
    assert os.environ.get("ANTHROPIC_API_KEY") is None and "ANTHROPIC_API_KEY" not in provider_keys.supplied()


def test_without_a_keyring_layer_a_dotenv_key_still_disconnects(world, monkeypatch):
    """이 판에 키링 층이 없으면(MK2 · `_provider` 범위 없음) 키링에는 지울 것이 없다 — `.env` 의 키는 예전처럼 끊긴다."""
    monkeypatch.setattr(provider_keys, "_module", lambda: None)
    world.dotenv.write_text(f"OPENAI_API_KEY={OLD_PLAIN}\nUNRELATED_SETTING=1\n", encoding="utf-8")
    os.environ["OPENAI_API_KEY"] = OLD_PLAIN
    res = disconnect(world.client, "OPENAI_API_KEY")
    assert res.status_code == 200 and res.json()["changed"] == ["OPENAI_API_KEY"]
    assert world.dotenv.read_text(encoding="utf-8") == "UNRELATED_SETTING=1\n" and os.environ.get("OPENAI_API_KEY") is None


def test_disconnecting_a_keyring_key_never_opens_the_dotenv(world, monkeypatch):
    """키가 키링에만 있으면 `.env` 를 열지 않는다(#219 검토 P2) — 예전에는 끊기의 마지막 단계가 `.env` 를 고치다 실패하면 키링의 칸과 출처 기억만
    지워진 채 이 프로세스의 사본이 남았고, 다시 누르면 셸의 키로 거절됐다."""
    from backend import credentials

    login(world.client)
    world.client.put(URL, json=secure("ANTHROPIC_API_KEY", SECRET))
    world.dotenv.write_text("UNRELATED_SETTING=1\n", encoding="utf-8")

    def locked(*_args, **_kwargs):
        raise AssertionError("a keyring-only key must not edit the .env file")
    monkeypatch.setattr(credentials, "edit_dotenv", locked)
    res = disconnect(world.client, "ANTHROPIC_API_KEY")
    assert res.status_code == 200 and res.json()["changed"] == ["ANTHROPIC_API_KEY"]
    assert world.secrets.entries == {} and os.environ.get("ANTHROPIC_API_KEY") is None
    assert "ANTHROPIC_API_KEY" not in provider_keys.supplied()
    assert world.dotenv.read_text(encoding="utf-8") == "UNRELATED_SETTING=1\n"


def test_a_dotenv_line_a_disconnect_cannot_remove_is_reported_and_a_retry_finishes(world, monkeypatch):
    """키링 · 이 프로세스에서는 끊었는데 `.env` 의 줄을 못 지웠다 — 끊기는 감사에 남고 409(`old_copy_left`)가 손으로 지울 줄을 알린다. 다시 누르면
    남은 줄만 지운다. 그사이 목록은 그 줄을 말하고, 키링에서 왔던 값은 꼬리 한 조각도 내지 않는다."""
    from backend import credentials

    real = credentials.edit_dotenv
    login(world.client)
    world.client.put(URL, json=secure("ANTHROPIC_API_KEY", SECRET))
    world.dotenv.write_text(f"ANTHROPIC_API_KEY={OLD_PLAIN}\n", encoding="utf-8")      # 저장 뒤 사람이 손으로 다시 넣은 줄

    def locked(*_args, **_kwargs):
        raise PermissionError("the .env file is locked")
    monkeypatch.setattr(credentials, "edit_dotenv", locked)
    res = disconnect(world.client, "ANTHROPIC_API_KEY")
    assert res.status_code == 409 and res.json() == {"detail": settings_connect.REMOVED_COPY_LEFT, "code": "old_copy_left"}
    assert world.secrets.entries == {} and os.environ.get("ANTHROPIC_API_KEY") is None
    assert "ANTHROPIC_API_KEY" not in provider_keys.supplied()
    assert OLD_PLAIN in world.dotenv.read_text(encoding="utf-8")
    assert "api_key_removed" in [r["kind"] for r in audit_rows(world.root)]
    listed = row(world.client.get(URL, headers=BEARER).json()["keys"], "ANTHROPIC_API_KEY")
    assert listed["source"] == "file" and listed["masked"].endswith(OLD_PLAIN[-4:])
    monkeypatch.setattr(credentials, "edit_dotenv", real)
    again = disconnect(world.client, "ANTHROPIC_API_KEY")
    assert again.status_code == 200 and again.json()["changed"] == ["ANTHROPIC_API_KEY"]
    assert OLD_PLAIN not in world.dotenv.read_text(encoding="utf-8")


def test_a_keyring_value_whose_entry_is_gone_is_still_listed_as_keyring_and_can_be_disconnected(world):
    """키링의 칸만 사라지고(다른 프로세스 · 손으로 지움) 이 프로세스에 그 값이 남았다 — 목록은 셸의 키로 그리지 않고(그러면 화면이 끊기를 내주지 않는다)
    꼬리도 그 값에서 내지 않는다. 끊기는 남은 사본을 치운다."""
    login(world.client)
    world.client.put(URL, json=secure("ANTHROPIC_API_KEY", SECRET))
    world.secrets.entries.clear()
    listed = row(world.client.get(URL, headers=BEARER).json()["keys"], "ANTHROPIC_API_KEY")
    assert (listed["source"], listed["configured"], listed["masked"]) == ("keyring", True, None)
    # `.env` 에 줄이 다시 생겨도 꼬리는 그 줄의 것뿐이다 — 이 프로세스의 값(키링에서 왔다)에서는 내지 않는다
    world.dotenv.write_text(f"ANTHROPIC_API_KEY={OLD_PLAIN}\n", encoding="utf-8")
    listed = row(world.client.get(URL, headers=BEARER).json()["keys"], "ANTHROPIC_API_KEY")
    assert listed["source"] == "file" and listed["masked"].endswith(OLD_PLAIN[-4:]) and SECRET[-4:] not in listed["masked"]
    res = disconnect(world.client, "ANTHROPIC_API_KEY")
    assert res.status_code == 200 and res.json()["changed"] == ["ANTHROPIC_API_KEY"] and os.environ.get("ANTHROPIC_API_KEY") is None
    assert OLD_PLAIN not in world.dotenv.read_text(encoding="utf-8")


# ── `.env` 의 옛 줄 — 같은 이름의 줄이 여럿이어도 ─────────────────────────────────────

def test_saving_removes_every_dotenv_copy_and_the_keyring_value_wins_after_restart(world, monkeypatch):
    """같은 이름의 줄이 여럿이면 모두 지운다(#219 검토 P1) — 예전에는 첫 줄만 지워, 다음 기동에 남은 옛 값이 키링의 새 값을 가렸다."""
    world.dotenv.write_text("# keep me\nOPENAI_API_KEY=old-one-TEST-ONLY\nUNRELATED_SETTING=1\nOPENAI_API_KEY=old-two-TEST-ONLY\n"
                            '  OPENAI_API_KEY = "old-three-TEST-ONLY"\n', encoding="utf-8")
    login(world.client)
    res = world.client.put(URL, json=secure("OPENAI_API_KEY", SECRET))
    assert res.status_code == 200, res.text
    text = world.dotenv.read_text(encoding="utf-8")
    assert text == "# keep me\nUNRELATED_SETTING=1\n" and "old-" not in text
    restart(monkeypatch, world.root)
    assert os.environ["OPENAI_API_KEY"] == SECRET


def test_disconnect_removes_every_dotenv_copy(world, monkeypatch):
    world.secrets.plant("_provider", "api-keys", "env.openai_api_key", SECRET)
    world.dotenv.write_text("OPENAI_API_KEY=old-one-TEST-ONLY\nOPENAI_API_KEY=old-two-TEST-ONLY\n", encoding="utf-8")
    os.environ["OPENAI_API_KEY"] = "old-one-TEST-ONLY"
    res = disconnect(world.client, "OPENAI_API_KEY")
    assert res.status_code == 200 and res.json()["changed"] == ["OPENAI_API_KEY"]
    assert "OPENAI_API_KEY" not in world.dotenv.read_text(encoding="utf-8") and world.secrets.entries == {}
    restart(monkeypatch, world.root)
    assert os.environ.get("OPENAI_API_KEY") is None


@pytest.mark.parametrize("text", [
    "FOO=x\u2028OPENAI_API_KEY=old-hidden-TEST-ONLY\n",                       # 한 줄 안에 숨은 줄 — `load_env` 는 U+2028 에서도 나눈다
    pytest.param("openai_api_key=old-lower-TEST-ONLY\n", marks=pytest.mark.skipif(os.name != "nt", reason="names ignore case only on Windows")),
], ids=["hidden-line", "lower-case-name"])
def test_a_dotenv_copy_nabla_cannot_remove_is_reported_not_hidden(world, monkeypatch, text):
    """`.env` 를 고치는 한 벌(`credentials.edit_dotenv`)이 지우지 못하는 꼴이어도 지웠다고 하지 않는다 — 다시 읽어 확인하고 409 로 알린다."""
    world.dotenv.write_text(text, encoding="utf-8")
    login(world.client)
    res = world.client.put(URL, json=secure("OPENAI_API_KEY", SECRET))
    assert res.status_code == 409 and res.json() == {"detail": settings_connect.OLD_COPY_LEFT, "code": "old_copy_left"}
    assert world.secrets.get("_provider", "api-keys", "env.openai_api_key") == SECRET
    restart(monkeypatch, world.root)
    assert os.environ["OPENAI_API_KEY"] != SECRET                              # 알린 까닭 — 그 줄이 다음 기동에 키링보다 먼저 올라온다


def unreadable_dotenv(monkeypatch, path):
    """`.env` 하나만 읽을 수 없게 한다(권한 오류) — 다른 파일은 그대로 읽힌다. 다시 읽히게 하는 함수를 돌려준다."""
    from pathlib import Path

    real_read = Path.read_text

    def read_text(self, *args, **kwargs):
        if self == path:
            raise PermissionError("the .env file cannot be read")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    return lambda: monkeypatch.setattr(Path, "read_text", real_read)


def test_a_disconnect_retry_while_the_dotenv_cannot_be_read_keeps_saying_so(world, monkeypatch):
    """키링의 키와 같은 이름의 `.env` 줄 — 그 파일을 읽을 수 없는 동안에는 몇 번을 다시 끊어도 성공(200)이 아니라 409(`old_copy_left`, 읽지 못했다)다.
    첫 끊기만 감사에 남고(키링 · 이 프로세스의 사본을 치웠다) 다시 끊기는 아무것도 바꾸지 않아 적지 않는다. 파일이 다시 읽히면 그 줄을 지우고 끝나며
    다시 띄워도 옛 값이 돌아오지 않는다(#219 리뷰 d P2 — 예전에는 둘째 끊기가 `200 changed=[]` 였고 다시 띄우면 옛 값이 돌아왔다)."""
    login(world.client)
    assert world.client.put(URL, json=secure("ANTHROPIC_API_KEY", SECRET)).status_code == 200
    world.dotenv.write_text(f"ANTHROPIC_API_KEY={OLD_PLAIN}\n", encoding="utf-8")      # 저장 뒤 사람이 손으로 다시 넣은 줄

    def removed():
        return [r for r in audit_rows(world.root) if r["kind"] == "api_key_removed"]

    readable_again = unreadable_dotenv(monkeypatch, world.dotenv)
    unread = {"detail": settings_connect.REMOVED_COPY_UNREAD, "code": "old_copy_left"}
    first = disconnect(world.client, "ANTHROPIC_API_KEY")
    assert first.status_code == 409 and first.json() == unread
    assert world.secrets.entries == {} and os.environ.get("ANTHROPIC_API_KEY") is None
    assert len(removed()) == 1
    for _ in range(2):
        again = disconnect(world.client, "ANTHROPIC_API_KEY")
        assert again.status_code == 409 and again.json() == unread
    assert len(removed()) == 1                                                        # 확인만 못 한 다시 끊기는 감사에 또 적지 않는다
    assert OLD_PLAIN.encode() in world.dotenv.read_bytes()
    readable_again()
    done = disconnect(world.client, "ANTHROPIC_API_KEY")
    assert done.status_code == 200 and done.json()["changed"] == ["ANTHROPIC_API_KEY"]
    assert OLD_PLAIN not in world.dotenv.read_text(encoding="utf-8") and len(removed()) == 2
    restart(monkeypatch, world.root)
    assert os.environ.get("ANTHROPIC_API_KEY") is None


def test_an_unreadable_dotenv_does_not_turn_a_shell_key_into_a_disconnect(world, monkeypatch):
    """셸이 정한 값은 `.env` 를 읽지 못해도 셸의 값이다 — 끊었다고 하지 않고 예전처럼 거절한다(이 프로세스의 사본도 그대로)."""
    world.dotenv.write_text("UNRELATED_SETTING=1\n", encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "shell-TEST-ONLY-value")
    env._NABLA_NAMES.discard(env._norm("OPENAI_API_KEY"))     # 셸의 값 — 같은 프로세스의 앞선 시험이 남긴 "Nabla 가 올렸다" 표지를 지운다(픽스처는 그 집합을 복사해 온다)
    unreadable_dotenv(monkeypatch, world.dotenv)
    res = disconnect(world.client, "OPENAI_API_KEY")
    assert res.status_code == 409 and res.json()["detail"] == settings_connect.SHELL_ONLY
    assert os.environ["OPENAI_API_KEY"] == "shell-TEST-ONLY-value"


def test_a_dotenv_file_nabla_cannot_read_is_reported_after_the_save(world):
    world.dotenv.write_bytes("OPENAI_API_KEY=old-utf16-TEST-ONLY\n".encode("utf-16"))
    login(world.client)
    res = world.client.put(URL, json=secure("OPENAI_API_KEY", SECRET))
    assert res.status_code == 409 and res.json() == {"detail": settings_connect.OLD_COPY_UNREAD, "code": "old_copy_left"}
    assert world.secrets.get("_provider", "api-keys", "env.openai_api_key") == SECRET and os.environ["OPENAI_API_KEY"] == SECRET


# ── MCP 서버가 받는 토큰 — 키링의 `mcp` 칸에 두고, 띄우는 자식의 환경에만 넘긴다 ─────────────────────────────

MCP_SYNTH = "SYNTH-TOKEN-7f3a-DO-NOT-USE"


def _mcp_servers(root, *servers):
    path = root / "registry" / "mcp.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"id": sid, "name": sid, "transport": "stdio", "command": sys.executable, "args": [], "cwd": None, "env": {},
             "secret_env": list(names), "enabled": True, "notes": "", "source": "user"} for sid, names in servers]
    path.write_text(json.dumps(rows), encoding="utf-8")


@needs("backend.mcp")
def test_an_mcp_token_is_kept_only_in_the_keyring_and_never_returned(world, monkeypatch):
    """MCP 서버만 받는 토큰은 키링의 `mcp` 칸에만 간다 — 이 프로세스의 환경에 올리지 않고(다음 기동의 `hydrate` 도 읽지 않는다), 응답은 있다 · 없다만
    말한다. `.env` 의 옛 줄은 지우고, 끊기는 확인된 삭제 뒤에만 성공이다(#219 검토 P1 유지)."""
    monkeypatch.setattr(api_keys, "slots", REAL_SLOTS)
    _mcp_servers(world.root, ("tracker", ["TRACKER_TOKEN"]))
    world.dotenv.write_text("TRACKER_TOKEN=old-plain-TEST-ONLY\nUNRELATED_SETTING=1\n", encoding="utf-8")
    listed = row(world.client.get(URL, headers=BEARER).json()["keys"], "TRACKER_TOKEN")
    assert (listed["mcp"], listed["mcp_only"], listed["source"]) == (True, True, "file")
    login(world.client)
    res = world.client.put(URL, json=secure("TRACKER_TOKEN", MCP_SYNTH))
    assert res.status_code == 200, res.text
    assert MCP_SYNTH not in res.text and res.headers["cache-control"] == "no-store"
    assert world.secrets.get("_provider", "mcp", "env.tracker_token") == MCP_SYNTH
    assert world.secrets.stored_fields() == ["env.tracker_token"]                     # `api-keys` 칸에는 없다
    assert os.environ.get("TRACKER_TOKEN") is None and "TRACKER_TOKEN" not in provider_keys.supplied()
    assert world.dotenv.read_text(encoding="utf-8") == "UNRELATED_SETTING=1\n"
    got = world.client.get(URL, headers=BEARER)
    assert MCP_SYNTH not in got.text
    listed = row(got.json()["keys"], "TRACKER_TOKEN")
    assert (listed["configured"], listed["source"], listed["masked"]) == (True, "keyring", None)
    assert ("api_key_saved", "API key saved in secure storage: TRACKER_TOKEN") in [(r["kind"], r["summary"]) for r in audit_rows(world.root)]
    restart(monkeypatch, world.root)
    assert os.environ.get("TRACKER_TOKEN") is None                                     # 기동이 올리지 않는다
    world.secrets.busy = True
    busy = disconnect(world.client, "TRACKER_TOKEN")
    assert busy.status_code == 409 and world.secrets.stored_fields() == ["env.tracker_token"]   # 지우기를 확인하지 못하면 끊었다고 하지 않는다
    world.secrets.busy = False
    done = disconnect(world.client, "TRACKER_TOKEN")
    assert done.status_code == 200 and done.json()["changed"] == ["TRACKER_TOKEN"] and world.secrets.entries == {}
    assert MCP_SYNTH not in everything_written(world.root)


@needs("backend.mcp")
def test_a_model_key_an_mcp_server_also_uses_reaches_it_only_through_the_child_env(world, monkeypatch, tmp_path_factory):
    """모델 키(키링 `api-keys` 칸 — 기동 때 환경에 올라온다)를 MCP 서버도 요구하면, CLI 의 설정 파일에는 자리표시자만 가고 값은 CLI 자식 env 에만 실린다.
    ACP 에이전트는 그 값을 받을 길이 없어 거절된다. 셸이 정한 비밀도 파일에는 자리표시자로만 간다(양성 대조 — 파일 길이 비밀을 싣는 길이다)."""
    from backend.mcp import registry as mcp_registry

    login(world.client)
    assert world.client.put(URL, json=secure("OPENAI_API_KEY", SECRET)).status_code == 200
    monkeypatch.setenv("TRACKER_TOKEN", "shell-value-TEST-ONLY")
    _mcp_servers(world.root, ("tracker", ["OPENAI_API_KEY", "TRACKER_TOKEN"]))
    mcp_registry.clear_cache()
    handoff = mcp_registry.SecretHandoff()
    path = mcp_registry.write_cli_mcp_config(tmp_path_factory.mktemp("cli-node"), ["tracker"], handoff=handoff)
    text = path.read_text(encoding="utf-8")
    assert SECRET not in text and "shell-value-TEST-ONLY" not in text
    assert "${NABLA_MCP_SECRET_OPENAI_API_KEY}" in text and "${NABLA_MCP_SECRET_TRACKER_TOKEN}" in text
    assert handoff.child_env() == {"NABLA_MCP_SECRET_OPENAI_API_KEY": SECRET, "NABLA_MCP_SECRET_TRACKER_TOKEN": "shell-value-TEST-ONLY"}
    with pytest.raises(mcp_registry.SecureTokenUnsupported) as caught:
        mcp_registry.acp_servers(["tracker"])
    assert caught.value.server_ids == ["tracker"] and SECRET not in str(caught.value)
    assert mcp_registry.check_connectable(mcp_registry.get_server("tracker")) == (True, "")
    tracker = next(s for s in mcp_registry.list_servers() if s["id"] == "tracker")
    assert {s["env"]: s["configured"] for s in tracker["secrets"]} == {"OPENAI_API_KEY": True, "TRACKER_TOKEN": True}
    assert "NABLA_MCP_SECRET_OPENAI_API_KEY" not in os.environ                         # 부모의 환경은 바꾸지 않는다


@needs("backend.mcp")
def test_an_mcp_token_shorter_than_eight_characters_is_refused_at_save(world, monkeypatch):
    """MCP 서버가 받는 이름은 8자 이상이어야 넣을 수 있다 — 가릴 수 없는 길이의 값은 넘기지도 않으므로(`mcp.registry.ShortSecret`) 넣을 때 먼저 말한다.
    경계는 7 · 8 이고 옛 `.env` 쓰기(`store` 없는 PUT)도 같다. 응답에 값은 없다(#219 리뷰 e P2)."""
    from backend.mcp import registry as mcp_registry

    monkeypatch.setattr(api_keys, "slots", REAL_SLOTS)
    _mcp_servers(world.root, ("tracker", ["TRACKER_TOKEN"]))
    login(world.client)
    short = world.client.put(URL, json=secure("TRACKER_TOKEN", "short7c"))
    assert short.status_code == 400 and short.json()["detail"] == mcp_registry.SHORT_TOKEN and "short7c" not in short.text
    assert world.secrets.entries == {}
    legacy = world.client.put(URL, json={"keys": {"TRACKER_TOKEN": "short7c"}}, headers=BEARER)
    assert legacy.status_code == 400 and legacy.json()["detail"] == mcp_registry.SHORT_TOKEN and "short7c" not in legacy.text
    assert not world.dotenv.exists() or "short7c" not in world.dotenv.read_text(encoding="utf-8")
    ok = world.client.put(URL, json=secure("TRACKER_TOKEN", "eight8ch"))
    assert ok.status_code == 200 and world.secrets.get("_provider", "mcp", "env.tracker_token") == "eight8ch"


PROBE_BODY = {"id": "tracker", "name": "tracker", "transport": "stdio", "command": sys.executable, "args": [], "secret_env": ["TRACKER_TOKEN"]}


@needs("backend.mcp")
@pytest.mark.parametrize("server_name", [f"tracker-{MCP_SYNTH}", {"id": MCP_SYNTH, "tags": [MCP_SYNTH]}], ids=["a text name", "a name that is not text"])
def test_the_connection_test_returns_only_redacted_names_for_a_token_a_server_repeats(world, monkeypatch, server_name):
    """Settings 의 MCP 연결 시험은 서버가 광고한 서버 이름 · 툴 이름을 그대로 돌려줬다(설명 · 오류는 이미 가렸다) — 서버가 받은 토큰을 거기 되풀이하면 응답에 값이 통째로
    실렸다(#219 리뷰 f P1). 이제 값이 든 이름은 가린 꼴(`lookup_<mcp-secret>`)로만 가고, 서버는 글이 아닌 이름(아무 JSON)을 보낼 수 있으므로 모양 안의 글도 가린다.
    평범한 이름은 그대로이고, 값은 띄운 서버의 env 에만 갔다."""
    from backend.mcp import client as mcp_client, registry as mcp_registry
    from backend.mcp.client import MCPTool

    world.secrets.plant("_provider", "mcp", "env.tracker_token", MCP_SYNTH)
    sent: dict = {}

    async def fake_probe(server, **_):
        sent["env"] = dict(server["env"])
        return mcp_client.ProbeResult(ok=True, server_name=server_name, duration=0.2, tools=[
            MCPTool(f"lookup_{MCP_SYNTH}", f"Look up with {MCP_SYNTH}", {}), MCPTool("search", "Search issues", {})])

    monkeypatch.setattr(mcp_client, "probe", fake_probe)
    login(world.client)
    res = world.client.post("/api/mcp/servers/probe", json=PROBE_BODY)
    assert res.status_code == 200, res.text
    assert sent["env"]["TRACKER_TOKEN"] == MCP_SYNTH                                     # 값은 띄운 서버의 env 에만 갔다
    body = res.json()
    assert body["ok"] is True and MCP_SYNTH not in res.text and not [f for f in _pieces(MCP_SYNTH) if f in res.text]
    expected = f"tracker-{mcp_registry.REDACTED}" if isinstance(server_name, str) else {"id": mcp_registry.REDACTED, "tags": [mcp_registry.REDACTED]}
    assert body["server_name"] == expected
    assert [t["name"] for t in body["tools"]] == [f"lookup_{mcp_registry.REDACTED}", "search"]
    assert body["tools"][0]["description"] == f"Look up with {mcp_registry.REDACTED}"


def _pieces(token):
    """토큰의 8자 조각 전부 — 응답에 이 가운데 하나라도 있으면 토큰의 일부가 샌 것이다."""
    return [token[i:i + 8] for i in range(len(token) - 7)]


@needs("backend.mcp")
def test_a_case_alias_in_an_mcp_definition_neither_makes_a_slot_nor_marks_a_model_key(world, monkeypatch):
    """손으로 고친 등록표 · Bundle 이 모델 키를 소문자 별칭으로 요구해도 열쇠 구멍이 생기지 않고, 모델 키의 칸을 MCP 의 것으로 칠하지도 않는다 — 그 선언은
    실행이 거절한다(`mcp.registry.canonical_secret_name`). 정규형 이름은 예전처럼 `mcp` 다(#219 리뷰 d P1 의 Settings 쪽 경계)."""
    from backend import repository_bundle_store

    monkeypatch.setattr(api_keys, "slots", REAL_SLOTS)
    monkeypatch.setattr(api_keys, "_catalog_rows",
                        lambda: [{"id": "openai-api", "provider": "openai", "api": {"api_key_env": "OPENAI_API_KEY"}}])
    monkeypatch.setattr(repository_bundle_store, "secret_names", lambda: {"openai_api_key", "Fixture_Token", "FIXTURE_TOKEN"})
    _mcp_servers(world.root, ("aliased", ["openai_api_key"]))
    slots = {s["env"]: s for s in api_keys.slots()}
    assert "openai_api_key" not in slots and "Fixture_Token" not in slots
    assert (slots["OPENAI_API_KEY"]["mcp"], slots["FIXTURE_TOKEN"]["mcp"], slots["FIXTURE_TOKEN"]["mcp_only"]) == (False, True, True)
    _mcp_servers(world.root, ("canonical", ["OPENAI_API_KEY"]))
    slots = {s["env"]: s for s in api_keys.slots()}
    assert (slots["OPENAI_API_KEY"]["mcp"], slots["OPENAI_API_KEY"]["mcp_only"]) == (True, False)


# ── 개인 에이전트의 연결 — 만들기만 한다 ─────────────────────────────────────────

def test_create_only_refuses_a_connection_made_after_the_window_read_the_name(world):
    """Another bot 의 만들기는 `create_only` 를 싣는다 — 창이 이름을 읽고(404) 보내기 전에 다른 곳(CLI · 다른 창)이 같은 이름의 연결을 만들었으면 서버가
    쓰기와 같은 잠금 안에서 409 로 거절하고 그 문서를 그대로 둔다(전송 · 권한 상한 · 기억 권한이 바뀌지 않는다). 조건은 저장하지 않고, 조건 없는 PUT 은
    예전처럼 문서를 바꾼다(#219 리뷰 d P2 — 예전에는 그 PUT 이 다른 곳에서 만든 연결을 갈아 끼웠다)."""
    login(world.client)
    assert world.client.get("/api/connections/my-bot").status_code == 404
    tasks.put_connection("my-bot", {"kind": "personal", "service": "other", "transport": "relay", "can": {"report": True, "memory_read": True},
                                    "allow": {"max_permission": "edits"}}, create_only=True)
    clash = world.client.put("/api/connections/my-bot", json={"kind": "personal", "service": "other", "create_only": True})
    assert clash.status_code == 409 and clash.json()["detail"] == "A connection with this ID already exists"
    kept = world.client.get("/api/connections/my-bot").json()
    assert (kept["transport"], kept["allow"]["max_permission"], kept["can"]["memory_read"]) == ("relay", "edits", True)
    made = world.client.put("/api/connections/new-bot", json={"kind": "personal", "service": "other", "create_only": True})
    assert made.status_code == 200 and "create_only" not in made.json()
    assert "create_only" not in json.loads((world.root / "inbox" / "connections" / "new-bot.json").read_text(encoding="utf-8"))
    assert world.client.put("/api/connections/x-bot", json={"kind": "personal", "create_only": "yes"}).status_code == 400
    replaced = world.client.put("/api/connections/my-bot", json={"kind": "personal", "service": "other"})
    assert replaced.status_code == 200 and replaced.json()["transport"] == "stdio"


# ── 구독 — 로그인 명령은 고정 표에서 ───────────────────────────────────────────

def test_the_agent_catalog_carries_the_official_sign_in_commands(world, monkeypatch):
    monkeypatch.setattr(agent_catalog, "detections", lambda refresh=False: {"installed": [], "distros": [], "errors": []})
    logins = world.client.get("/api/agent-catalog", headers=BEARER).json()["logins"]
    assert set(logins) == set(LOGIN_COMMANDS)
    assert logins["claude"] == {"command": "claude auth login", "docs": LOGIN_COMMANDS["claude"][1], "device": None}
    assert logins["copilot"]["command"] == "copilot login"
    assert logins["copilot"]["device"] == {"command": "copilot login --device-code", "site": "https://github.com/login/device"}
    assert logins["codex"]["device"]["command"] == "codex login --device-auth"
    for hid, entry in logins.items():                     # 장치 코드 길은 같은 CLI 의 같은 로그인 명령에 붙은 플래그다
        assert entry["docs"].startswith("https://")
        if entry["device"]:
            assert entry["device"]["command"].startswith(entry["command"] + " --"), hid


# ── 원격 MCP 주소 ─────────────────────────────────────────────────────────

# `mcp_oauth.configure` 가 남기는 설정 - issuer 는 게이트웨이의 공개 이름 하나의 HTTPS 출처다(주인 결정 2026-11-02)
USER = {"email": "private-mail@example.test", "created_at": "2026-10-23T00:00:00Z", "tools": ["get_duties"]}
GOOD = {"issuer": "https://mcp.nablanous.com", "resource": "https://mcp.nablanous.com/mcp", "users": {"dot": USER}}


def _oauth_state(settings, **extra):
    path = settings_connect.oauth_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": 2, "settings": settings, **extra}), encoding="utf-8")
    return path


@needs("backend.mcp")
def test_the_connections_list_carries_the_address_only_when_configured(world):
    first = world.client.get("/api/connections", headers=BEARER).json()
    assert first["remote_mcp"] == settings_connect.NOT_CONFIGURED and first["connections"] == []
    _oauth_state(GOOD, access={"digest-of-a-token-abc123": {"family": "f"}}, clients={"client-xyz": {}})
    res = world.client.get("/api/connections", headers=BEARER)
    assert res.json()["remote_mcp"] == {"configured": True, "url": GOOD["resource"], "source": "oauth", "oauth_connections": []}
    assert "digest-of-a-token-abc123" not in res.text and "client-xyz" not in res.text and "get_duties" not in res.text
    assert "private-mail" not in res.text


@needs("backend.mcp")
def test_remote_tools_require_live_scope_profile_capability_and_directional_peer(world):
    from backend.mcp import oauth_scopes as scopes, remote_gateway

    dot = tasks.put_connection("dot", {"kind": "personal", "service": "chatgpt", "tenant": "team",
                                       "can": {"messages": True, "report": True, "memory_read": False, "memory_write": False}, "allow": {"message_peers": ["muse"]}})
    tasks.put_connection("muse", {"kind": "personal", "service": "other", "tenant": "team", "can": {"messages": True}})
    family = {"connection": "dot", "expires": 4102444800, "revoked": False}
    read = {"scope": scopes.MESSAGES_READ, "family": "f", "expires": 4102444800}
    write = {**read, "scope": " ".join([scopes.MESSAGES_READ, scopes.MESSAGES_WRITE, scopes.WRITE])}

    def summary(profile, *grants):
        user = {**USER, "created_at": dot["created_at"], "tenant": "team", "tools": sorted(remote_gateway.PROFILES[profile])}
        _oauth_state({**GOOD, "users": {"dot": user}}, families={"f": family}, access=dict(enumerate(grants)))
        view = world.client.get("/api/connections", headers=BEARER).json()["remote_mcp"]
        assert "private-mail" not in json.dumps(view) and "scope" not in json.dumps(view)
        return view.get("access", {}).get("dot")

    assert summary("read-only", write) == {"tools": ["list_team", "message_status"]}
    assert summary("read-write", read, write) == {"tools": ["check_inbox", "list_team", "message_status"]}
    assert summary("read-write", write) == {"tools": ["check_inbox", "introduce_yourself", "list_team", "message_status", "send_message", "submit_report"]}
    tasks.revoke_connection("muse")
    assert "send_message" not in summary("read-write", write)["tools"]
    assert summary("read-write", {**read, "expires": 0}) is None
    family["revoked"] = True
    assert summary("read-write", write) == {"reconnect": True}


@needs("backend.mcp")
def test_remote_send_message_counts_the_assistants_the_trust_policy_opens(world):
    """짝 목록이 비어도 주인의 신뢰 정책(D741 `open_messages`, 기본 켜짐)이 연 같은 주인의 비서가 있으면 `send_message` 가 남는다 - 보내기의
    `allowed_peer` 와 같은 판정이다. 정책을 끄거나, 하나뿐인 상대가 Messages 를 끄거나, 상대가 주인의 테두리 밖의 다른 구역이면 빠진다."""
    from backend import agent_trust
    from backend.mcp import oauth_scopes as scopes, remote_gateway

    dot = tasks.put_connection("dot", {"kind": "personal", "service": "chatgpt", "tenant": "dot", "can": {"messages": True, "report": True, "memory_read": False, "memory_write": False}})
    muse = {"kind": "personal", "service": "other", "tenant": "muse", "can": {"messages": True}}
    tasks.put_connection("muse", muse)
    assert not (dot.get("allow") or {}).get("message_peers")                                    # 짝은 하나도 없다
    write = {"scope": " ".join([scopes.MESSAGES_READ, scopes.MESSAGES_WRITE, scopes.WRITE]), "family": "f", "expires": 4102444800}
    user = {**USER, "created_at": dot["created_at"], "tenant": "dot", "tools": sorted(remote_gateway.PROFILES["read-write"])}
    _oauth_state({**GOOD, "users": {"dot": user}}, families={"f": {"connection": "dot", "expires": 4102444800, "revoked": False}},
                 access={"0": write})

    def tools():
        return world.client.get("/api/connections", headers=BEARER).json()["remote_mcp"]["access"]["dot"]["tools"]

    assert tools() == ["check_inbox", "introduce_yourself", "list_team", "message_status", "send_message", "submit_report"]
    agent_trust.set_policy({"open_messages": False}, session=False)
    assert tools() == ["check_inbox", "introduce_yourself", "list_team", "message_status", "submit_report"]          # 정책을 끄면 보낼 곳이 없다
    agent_trust.set_policy({"open_messages": True}, session=True)
    assert "send_message" in tools()
    tasks.put_connection("muse", {**muse, "can": {"messages": False}})
    assert "send_message" not in tools()                                                      # 하나뿐인 상대가 Messages 를 껐다
    tasks.revoke_connection("muse")
    tasks.put_connection("outsider", {"kind": "personal", "service": "other", "tenant": "team-x", "can": {"messages": True}})
    assert "send_message" not in tools()                                                      # 테두리 밖의 다른 구역은 정책이 열지 않는다


@needs("backend.mcp")
def test_an_oauth_connection_is_listed_only_while_it_is_the_same_live_connection(world):
    dot = tasks.put_connection("dot", {"kind": "personal", "service": "chatgpt", "tenant": "dot"})
    muse = tasks.put_connection("muse", {"kind": "personal", "service": "other", "tenant": "muse"})
    _oauth_state({**GOOD, "users": {"dot": {**USER, "created_at": dot["created_at"]}, "muse": {**USER, "created_at": muse["created_at"]}}})
    assert settings_connect.remote_mcp()["oauth_connections"] == ["dot", "muse"]
    tasks.revoke_connection("dot")
    assert settings_connect.remote_mcp()["oauth_connections"] == ["muse"]


@needs("backend.mcp")
def test_a_live_oauth_connection_without_a_tenant_is_not_ready(world):
    """공개 게이트웨이는 구역(`tenant`)이 없는 연결을 받지 않는다 - 주소는 설정대로 보이지만 그 연결로 붙을 준비는 되지 않았다."""
    conn = tasks.put_connection("dot", {"kind": "personal", "service": "chatgpt"})
    _oauth_state({**GOOD, "users": {"dot": {**USER, "created_at": conn["created_at"]}}})
    assert settings_connect.remote_mcp() == {"configured": True, "url": GOOD["resource"], "source": "oauth", "oauth_connections": []}


@pytest.mark.parametrize("issuer", ["https://mcp.nablanous.com", "https://desk.example.com", "https://mcp.team-7.example.org"])
@needs("backend.mcp")
def test_any_public_name_the_gateway_takes_is_shown(world, issuer):
    _oauth_state({**GOOD, "issuer": issuer, "resource": issuer + "/mcp"})
    assert settings_connect.remote_mcp()["url"] == issuer + "/mcp"


@pytest.mark.parametrize("change", [
    {"issuer": "http://mcp.nablanous.com", "resource": "http://mcp.nablanous.com/mcp"},
    # Tailscale(Funnel) 이름은 포트 · 경로가 없어도 공개 입구가 아니다 - 옛 Funnel 설정이 남긴 파일은 설정 안 됨으로 읽힌다
    {"issuer": "https://desk.example-tail.ts.net", "resource": "https://desk.example-tail.ts.net/mcp"},
    {"issuer": "https://desk.example-tail.ts.net:8443", "resource": "https://desk.example-tail.ts.net:8443/mcp"},
    {"issuer": "https://mcp.nablanous.com:443", "resource": "https://mcp.nablanous.com:443/mcp"},
    {"issuer": "https://mcp.nablanous.com:8443", "resource": "https://mcp.nablanous.com:8443/mcp"},
    {"issuer": "https://localhost", "resource": "https://localhost/mcp"},
    {"issuer": "https://127.0.0.1", "resource": "https://127.0.0.1/mcp"},
    {"issuer": "https://nabla.internal", "resource": "https://nabla.internal/mcp"},
    {"issuer": "https://MCP.nablanous.com", "resource": "https://MCP.nablanous.com/mcp"},
    {"resource": "https://other.nablanous.com/mcp"},
    {"issuer": "https://mcp.nablanous.com/x", "resource": "https://mcp.nablanous.com/x/mcp"},
    {"issuer": "https://user:pass@mcp.nablanous.com", "resource": "https://user:pass@mcp.nablanous.com/mcp"},
    {"issuer": "https://mcp.nablanous.com?x=1", "resource": "https://mcp.nablanous.com?x=1/mcp"},
    {"issuer": None},
])
def test_an_address_that_does_not_fit_is_not_configured(world, change):
    _oauth_state({**GOOD, **change})
    assert settings_connect.remote_mcp() == settings_connect.NOT_CONFIGURED


@pytest.mark.parametrize("text", ["", "not json", "[]", json.dumps({"settings": None}), json.dumps({"settings": "x"})])
def test_a_missing_or_broken_state_file_is_not_configured(world, text):
    path = settings_connect.oauth_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    assert settings_connect.remote_mcp() == settings_connect.NOT_CONFIGURED


def test_reading_the_address_never_writes_the_state_file(world):
    path = _oauth_state(GOOD)
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    settings_connect.remote_mcp()
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


# ── 다른 PR 의 모듈과의 계약 — 그 모듈이 main 에 들어오면 저절로 돈다 ─────────────────────────

@pytest.mark.skipif(importlib.util.find_spec("backend.mcp_oauth") is None, reason="#205 (dot OAuth) is not merged yet")
def test_contract_with_the_dot_oauth_settings(world):
    from backend import mcp_oauth

    assert mcp_oauth.store_path() == settings_connect.oauth_state_path()
    tasks.put_connection("dot", {"kind": "personal", "service": "chatgpt", "tenant": "dot"})
    mcp_oauth.configure("https://mcp.nablanous.com", {"dot": ("owner@example.test", ["get_duties"])})
    seen = settings_connect.remote_mcp()
    assert seen["url"] == "https://mcp.nablanous.com/mcp" and seen["oauth_connections"] == ["dot"]


# ── 실제 MK2 모듈과의 계약 — 키링만 conftest 의 봉인(`_hermetic_keyring`, 메모리)이다 ─────────────────────────

@pytest.fixture
def real_secrets(world, monkeypatch, fake_keyring):
    """`provider_keys` 가 가짜 대신 실제 `backend.app_secrets` 를 부르게 한다 — 예약 범위 · 잠금 · 나눠 담기 · 색인이 모두 진짜다."""
    from backend import app_secrets

    monkeypatch.setattr(provider_keys, "_module", lambda: app_secrets)
    return SimpleNamespace(module=app_secrets, keyring=fake_keyring)


def test_contract_with_the_real_app_secrets(world, real_secrets):
    """MK2 의 실제 모듈로 넣고 · 읽고 · 끊는다 — 예약 범위 `_provider` · 잠금 · 왕복 · 지우기가 `provider_keys` 의 가정과 맞는가.

    #219: MK2 가 `APP_PROVIDER` 를 내면 넣기 · 끊기가 늘 503 이었다 — 잠금 밖에서 `put` · `delete` 를 불러 `LockNotHeld` 가 났고 그것을 "쓸 수 없다"
    로 읽었다. 그 전에는 MK2 가 `_provider` 를 에이전트 id 로 받지 않았다. 가짜가 잠금을 재지 않아 가짜로 도는 시험은 초록이었고, 이 시험은 그 이름이
    없어 건너뛰고 있었다."""
    app_secrets, keyring = real_secrets.module, real_secrets.keyring
    field = app_secrets.env_field("OPENAI_API_KEY")
    assert world.client.get(URL, headers=BEARER).json()["secure_storage"] == {"available": True, "backend": "hermetic", "reason": None}
    login(world.client)
    res = world.client.put(URL, json=secure("OPENAI_API_KEY", SECRET))
    assert res.status_code == 200 and res.json()["changed"] == ["OPENAI_API_KEY"] and SECRET not in res.text
    assert row(res.json()["keys"], "OPENAI_API_KEY")["source"] == "keyring"
    assert app_secrets.get(app_secrets.APP_PROVIDER, provider_keys.APP, field) == SECRET
    assert app_secrets.apps(app_secrets.APP_PROVIDER) == [provider_keys.APP]
    assert provider_keys.stored() == {"OPENAI_API_KEY"}
    assert (app_secrets.locks_dir(world.root) / "secrets-_provider.lock").is_file()
    assert not app_secrets.held(app_secrets.APP_PROVIDER)                       # 잠금은 그 요청 안에서만 쥐었다
    assert SECRET not in everything_written(world.root)
    res = world.client.put(URL, json=secure("OPENAI_API_KEY", ""), headers=BEARER)
    assert res.status_code == 200 and res.json()["changed"] == ["OPENAI_API_KEY"]
    assert provider_keys.stored() == set() and app_secrets.get(app_secrets.APP_PROVIDER, provider_keys.APP, field) is None
    assert keyring.targets() == []                                               # 값 · 조각 · 색인의 두 판까지 하나도 남지 않는다
    assert os.environ.get("OPENAI_API_KEY") is None
    again = world.client.put(URL, json=secure("OPENAI_API_KEY", ""), headers=BEARER)
    assert again.status_code == 200 and again.json()["changed"] == []


@needs("backend.mcp")
def test_an_mcp_token_round_trips_through_the_real_app_secrets(world, real_secrets, monkeypatch):
    """MCP 토큰은 실제 모듈에서도 `mcp` 칸에만 간다 — 이 프로세스 환경에 올리지 않고, 띄우기 직전의 읽기(`secret`)만 값을 받는다."""
    monkeypatch.setattr(api_keys, "slots", REAL_SLOTS)
    _mcp_servers(world.root, ("tracker", ["TRACKER_TOKEN"]))
    login(world.client)
    res = world.client.put(URL, json=secure("TRACKER_TOKEN", MCP_SYNTH))
    assert res.status_code == 200, res.text
    assert provider_keys.secret("TRACKER_TOKEN") == MCP_SYNTH and os.environ.get("TRACKER_TOKEN") is None
    assert provider_keys.stored() == set() and provider_keys.stored(app=provider_keys.MCP_APP) == {"TRACKER_TOKEN"}
    assert disconnect(world.client, "TRACKER_TOKEN").status_code == 200
    assert provider_keys.secret("TRACKER_TOKEN") is None and real_secrets.keyring.targets() == []


def test_a_busy_provider_lock_is_a_conflict_and_changes_nothing(world, real_secrets, monkeypatch):
    """다른 창 · 프로세스가 `_provider` 잠금을 쥐고 있으면 넣기도 끊기도 409 `BUSY` 이고 아무것도 바꾸지 않는다 — 실제 파일 잠금(`backend.filelock`)으로
    잰다. 잠금을 기다리는 시간만 줄인다(기본 60초). 잠금이 풀리면 다시 누르는 것으로 끝난다."""
    from backend import filelock

    app_secrets = real_secrets.module
    login(world.client)
    assert world.client.put(URL, json=secure("OPENAI_API_KEY", SECRET)).status_code == 200
    monkeypatch.setattr(filelock, "_TIMEOUT_SEC", 0.2)
    holding, release = threading.Event(), threading.Event()

    def hold():
        with app_secrets.lock(app_secrets.APP_PROVIDER, root=world.root):
            holding.set()
            release.wait(30)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    try:
        assert holding.wait(10)
        saved = world.client.put(URL, json=secure("OPENAI_API_KEY", SECRET + "-new"))
        removed = disconnect(world.client, "OPENAI_API_KEY")
    finally:
        release.set()
        holder.join(10)
    for res in (saved, removed):
        assert res.status_code == 409 and res.json()["detail"] == provider_keys.BUSY
    assert app_secrets.get(app_secrets.APP_PROVIDER, provider_keys.APP, app_secrets.env_field("OPENAI_API_KEY")) == SECRET
    assert os.environ["OPENAI_API_KEY"] == SECRET and "OPENAI_API_KEY" in provider_keys.supplied()
    assert [r["kind"] for r in audit_rows(world.root)].count("api_key_saved") == 1
    again = disconnect(world.client, "OPENAI_API_KEY")
    assert again.status_code == 200 and again.json()["changed"] == ["OPENAI_API_KEY"]


def test_a_disconnect_that_overlaps_a_save_waits_for_it_and_leaves_no_copy(world, monkeypatch):
    """넣기와 끊기가 겹치면 끊긴 키가 이 프로세스에 출처 없이 남아 상태 읽기가 꼬리를 낼 수 있었다(#293 리뷰). 넣기 · 끊기는 이 프로세스 안에서
    차례로 돌아(`settings_connect._CHANGING`) 넣기가 키링에 쓰고 이 프로세스에 올리기 직전에 들어온 끊기는 그 넣기가 끝나기를 기다린다. 둘이
    끝나면 키링 · 이 프로세스의 사본 · 출처가 모두 비고 상태는 꼬리를 내지 않는다. 올리기 직전을 멈춰 겹침을 만든다(실제 스레드)."""
    from backend import credentials

    name = "ANTHROPIC_API_KEY"
    entered, release = threading.Event(), threading.Event()
    real_publish = provider_keys.publish

    def paused_publish(*args, **kwargs):
        entered.set()                          # 키링에는 들어갔고 이 프로세스에는 아직이다
        assert release.wait(10)
        real_publish(*args, **kwargs)

    monkeypatch.setattr(provider_keys, "publish", paused_publish)
    errors = []

    def run(fn, *args):
        try:
            fn(*args)
        except BaseException as exc:  # noqa: BLE001 — 스레드의 실패를 시험으로 옮긴다
            errors.append(exc)

    saver = threading.Thread(target=run, args=(settings_connect.save_key, name, SECRET))
    saver.start()
    assert entered.wait(10)
    remover = threading.Thread(target=run, args=(settings_connect.remove_key, name))
    remover.start()
    remover.join(0.3)
    assert remover.is_alive()                  # 넣기가 끝나기를 기다린다
    release.set()
    saver.join(10)
    remover.join(10)
    assert not saver.is_alive() and not remover.is_alive() and errors == []
    assert os.environ.get(name) is None and name not in provider_keys.supplied()
    assert name not in provider_keys.stored(root=world.root)
    st = credentials.status(credentials.STORE_NABLA, name)
    assert (st["configured"], st["masked"]) == (False, None)
