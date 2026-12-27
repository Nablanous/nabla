"""Settings › Connections 의 API 키 저장(`backend.provider_keys`) — MK2 키링 계약만 부르고, 값은 밖으로 나가지 않는다.

키링은 `tests/_fake_app_secrets.py` 의 메모리 가짜다(`provider_keys._module` 을 바꾼다) — 실제 OS 키링 · 실제 계정에 닿지 않는다. 가짜도 MK2
처럼 쓰기 · 지우기를 `_provider` 잠금 안에서만 받는다(#219). MK2 를 읽지 못하거나 `_provider` 범위가 없는 판에서 아무것도 쓰지 않고 "준비되지
않았다" 고 말하는 것도 잰다. 실제 MK2 모듈과의 계약은 `tests/surface/test_settings_connect_api.py` 가 conftest 의 키링 봉인 아래에서 잰다.
"""
from __future__ import annotations

import contextlib
import logging
import os
import threading

import pytest

from _fake_app_secrets import FakeAppSecrets
from backend import env, provider_keys

SECRET = "sk-test-NOT-A-REAL-KEY-7f3c9a"


@pytest.fixture
def fake(monkeypatch, tmp_path):
    secrets = FakeAppSecrets()
    monkeypatch.setattr(provider_keys, "_module", lambda: secrets)
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    monkeypatch.setattr(provider_keys, "_SUPPLIED", set())
    return secrets


@pytest.fixture
def clean_names(monkeypatch):
    """시험이 올리는 이름을 시험 끝에 치운다 — `hydrate` 는 `os.environ` 에 직접 쓴다."""
    names = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY")
    for name in names:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(env, "_NABLA_NAMES", set(env._NABLA_NAMES))
    yield names
    for name in names:
        os.environ.pop(name, None)


def test_without_mk2_nothing_is_stored_and_the_screen_says_why(monkeypatch):
    monkeypatch.setattr(provider_keys, "_module", lambda: None)
    assert provider_keys.status() == {"available": False, "backend": None, "reason": provider_keys.NOT_READY}
    with pytest.raises(provider_keys.Unavailable) as caught:
        provider_keys.put("ANTHROPIC_API_KEY", SECRET)
    assert str(caught.value) == provider_keys.NOT_READY
    assert provider_keys.stored() == set()
    assert provider_keys.hydrate(environ={}) == []


def test_without_the_provider_scope_mk2_is_not_used(monkeypatch):
    """MK2 가 있어도 `APP_PROVIDER` 를 내기 전에는 쓰지 않는다 — 다른 범위(`_client`)로 비켜 가지 않는다."""
    secrets = FakeAppSecrets(provider_scope=False)
    monkeypatch.setattr(provider_keys, "_module", lambda: secrets)
    assert provider_keys.status()["available"] is False
    with pytest.raises(provider_keys.Unavailable):
        provider_keys.put("ANTHROPIC_API_KEY", SECRET)
    assert secrets.calls == [] and secrets.entries == {}


def test_status_names_the_backend_and_reports_an_unavailable_keyring(fake):
    assert provider_keys.status() == {"available": True, "backend": "hermetic", "reason": None}
    fake.broken = True
    assert provider_keys.status() == {"available": False, "backend": None, "reason": fake.UNAVAILABLE_MESSAGE}


def test_put_stores_under_the_provider_scope_and_one_field_per_name(fake, tmp_path):
    provider_keys.put("ANTHROPIC_API_KEY", SECRET, root=tmp_path)
    assert fake.stored_fields() == ["env.anthropic_api_key"]
    # MK2 의 쓰기는 그 범위의 잠금 안에서만 된다 — 잡고 · 쓰고 · 놓는다(#219)
    assert fake.calls == [("lock", "_provider", "", ""), ("put", "_provider", "api-keys", "env.anthropic_api_key"),
                          ("unlock", "_provider", "", "")]
    assert not fake.held("_provider", root=tmp_path)
    assert provider_keys.stored(root=tmp_path) == {"ANTHROPIC_API_KEY"}
    assert "ANTHROPIC_API_KEY" in provider_keys.supplied()
    fake.calls.clear()
    assert provider_keys.remove("ANTHROPIC_API_KEY", root=tmp_path) is True
    # 지운 뒤 다시 읽어 확인한다 — 지우기만 믿지 않고, 지우기와 확인이 한 잠금 안이다
    assert [op for op, *_ in fake.calls] == ["lock", "delete", "get", "unlock"]
    assert not fake.held("_provider", root=tmp_path)
    assert provider_keys.stored(root=tmp_path) == set()
    # 출처의 기억은 지우는 쪽이 환경의 사본과 함께 잊는다(`forget`) — `remove` 는 건드리지 않는다
    assert "ANTHROPIC_API_KEY" in provider_keys.supplied()
    provider_keys.forget("ANTHROPIC_API_KEY")
    assert "ANTHROPIC_API_KEY" not in provider_keys.supplied()
    assert provider_keys.remove("ANTHROPIC_API_KEY", root=tmp_path) is False


@pytest.mark.parametrize("break_it, error, message", [
    (lambda f: setattr(f, "busy", True), provider_keys.Busy, provider_keys.BUSY),
    (lambda f: setattr(f, "broken", True), provider_keys.Unavailable, "Secure storage is not available on this computer"),
    (lambda f: f.busy_ops.add("lock"), provider_keys.Busy, provider_keys.BUSY),                                     # 다른 쪽이 잠금을 쥐고 있다
    (lambda f: f.fail_ops.add("get"), provider_keys.Unavailable, "Secure storage is not available on this computer"),   # 지운 뒤 확인을 못 읽었다
    (lambda f: setattr(f, "sticky", True), provider_keys.Unavailable, provider_keys.NOT_REMOVED),                      # 지웠다는데 남았다
])
def test_remove_reports_a_keyring_failure_instead_of_success(fake, tmp_path, break_it, error, message):
    """키링을 쓸 수 없거나 바쁘거나 지우기가 먹지 않으면 끊었다고 말하지 않는다 — 그대로 두면 다음 기동의 `hydrate` 가 되살린다."""
    provider_keys.put("ANTHROPIC_API_KEY", SECRET, root=tmp_path)
    break_it(fake)
    with pytest.raises(error) as caught:
        provider_keys.remove("ANTHROPIC_API_KEY", root=tmp_path)
    assert str(caught.value) == message and SECRET not in str(caught.value)
    assert caught.value.__context__ is None
    assert "ANTHROPIC_API_KEY" in provider_keys.supplied()


@pytest.mark.parametrize("module", [None, FakeAppSecrets(provider_scope=False)])
def test_remove_without_a_keyring_layer_has_nothing_to_remove(monkeypatch, module):
    """이 판에 키링 층이 아예 없으면(MK2 없음 · `_provider` 범위 없음) 이 판은 키를 둘 수도 올릴 수도 없다 — 지울 것이 없다(`.env` 의 키 끊기를 막지 않는다)."""
    monkeypatch.setattr(provider_keys, "_module", lambda: module)
    assert provider_keys.remove("ANTHROPIC_API_KEY") is False
    assert module is None or module.calls == []


# ── 잠금 — MK2 의 쓰기 · 지우기는 `_provider` 잠금 안에서만(#219) ─────────────────────────────

def _attempt(write, seen):
    try:
        write()
    except Exception as exc:  # noqa: BLE001 — 다른 스레드에서 난 예외를 그대로 모은다
        seen.append(exc)


def test_the_fake_refuses_writes_outside_the_lock_like_mk2(fake, tmp_path):
    """가짜도 MK2 처럼 잠금을 잰다 — 쓰기 · 지우기는 그 범위 · 뿌리의 잠금을 이 스레드가 쥐었을 때만 되고, 밖이면 키링을 만지기 전에 `LockNotHeld` 다.
    이것이 없어서 잠금 없이 쓰던 `provider_keys` 가 가짜로 도는 시험에서는 초록, 실제 MK2 에서는 넣기 · 끊기가 늘 503 이었다(#219)."""
    field = "env.anthropic_api_key"

    def put():
        fake.put("_provider", "api-keys", field, SECRET, root=tmp_path)

    def delete():
        return fake.delete("_provider", "api-keys", field, root=tmp_path)

    for write in (put, delete):
        with pytest.raises(fake.LockNotHeld) as caught:
            write()
        assert str(caught.value) == fake.LOCK_MESSAGE and SECRET not in str(caught.value)
    assert fake.calls == [] and fake.entries == {}                        # 키링에 닿기 전에 거절했다
    # 다른 범위 · 다른 뿌리의 잠금으로는 안 된다
    with fake.lock("_client", root=tmp_path), fake.lock("_provider", root=tmp_path / "other-root"):
        with pytest.raises(fake.LockNotHeld):
            put()
    # 다른 스레드가 쥔 잠금으로도 안 된다
    seen: list = []
    with fake.lock("_provider", root=tmp_path):
        worker = threading.Thread(target=_attempt, args=(put, seen))
        worker.start()
        worker.join(10)
    assert [type(exc) for exc in seen] == [fake.LockNotHeld] and fake.entries == {}
    # 쥔 스레드에서는 되고, 다시 잡아도 기다리지 않는다
    with fake.lock("_provider", root=tmp_path):
        with fake.lock("_provider", root=tmp_path):
            put()
        assert fake.held("_provider", root=tmp_path)
        assert delete() is True
    assert not fake.held("_provider", root=tmp_path)
    # with 블록이 예외로 끝나도 풀린다
    with pytest.raises(RuntimeError):
        with fake.lock("_provider", root=tmp_path):
            raise RuntimeError("the body failed")
    assert not fake.held("_provider", root=tmp_path)


def test_a_lock_that_cannot_be_taken_in_time_is_busy_and_changes_nothing(fake, tmp_path):
    """다른 창 · 프로세스가 `_provider` 잠금을 쥐고 있어 제때 못 잡으면(`TimeoutError`) 넣기도 끊기도 `Busy`(라우트의 409)이고 아무것도 바꾸지 않는다."""
    provider_keys.put("ANTHROPIC_API_KEY", SECRET, root=tmp_path)
    fake.busy_ops.add("lock")
    fake.calls.clear()
    for attempt in (lambda: provider_keys.put("ANTHROPIC_API_KEY", SECRET + "-new", root=tmp_path),
                    lambda: provider_keys.remove("ANTHROPIC_API_KEY", root=tmp_path)):
        with pytest.raises(provider_keys.Busy) as caught:
            attempt()
        assert str(caught.value) == provider_keys.BUSY and caught.value.__context__ is None
    assert [op for op, *_ in fake.calls] == ["lock", "lock"]           # 잠금을 기다리다 그만뒀다 — 쓰지도 지우지도 않았다
    fake.busy_ops.clear()
    assert fake.get("_provider", "api-keys", "env.anthropic_api_key", root=tmp_path) == SECRET


def test_a_write_outside_the_lock_is_a_defect_not_an_outage(fake, tmp_path, monkeypatch):
    """잠금 밖의 쓰기는 이 모듈의 결함이다 — MK2 의 `LockNotHeld` 를 "키링을 쓸 수 없다"(`Unavailable`, 라우트의 503)로 바꾸지 않고 그대로 낸다.
    #219 에서는 그렇게 가려져 넣기 · 끊기가 키링 고장처럼 보였다. 잠금을 잡지 않는 판을 흉내 내려고 가짜의 잠금을 아무것도 쥐지 않는 것으로 바꾼다."""
    provider_keys.put("ANTHROPIC_API_KEY", SECRET, root=tmp_path)
    monkeypatch.setattr(fake, "lock", lambda *_args, **_kwargs: contextlib.nullcontext())
    for attempt in (lambda: provider_keys.put("OPENAI_API_KEY", SECRET, root=tmp_path),
                    lambda: provider_keys.remove("ANTHROPIC_API_KEY", root=tmp_path)):
        with pytest.raises(fake.LockNotHeld) as caught:
            attempt()
        assert not isinstance(caught.value, provider_keys.Unavailable)
        assert str(caught.value) == fake.LOCK_MESSAGE and SECRET not in str(caught.value)
        assert caught.value.__context__ is None
    assert fake.stored_fields() == ["env.anthropic_api_key"]


@pytest.mark.parametrize("flag, error, message", [
    ("broken", provider_keys.Unavailable, "Secure storage is not available on this computer"),
    ("busy", provider_keys.Busy, provider_keys.BUSY),
])
def test_failures_carry_fixed_sentences_and_no_chained_exception(fake, flag, error, message):
    setattr(fake, flag, True)
    with pytest.raises(error) as caught:
        provider_keys.put("ANTHROPIC_API_KEY", SECRET)
    assert str(caught.value) == message and SECRET not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__context__ is None


def test_a_refused_value_does_not_echo_it(fake):
    with pytest.raises(ValueError) as caught:
        provider_keys.put("ANTHROPIC_API_KEY", "bad\x00" + SECRET)
    assert str(caught.value) == provider_keys.REFUSED and SECRET not in str(caught.value)
    assert caught.value.__context__ is None


@pytest.mark.parametrize("field, name", [
    ("env.anthropic_api_key", "ANTHROPIC_API_KEY"),
    ("env.path", None),                      # 예약 이름 — 환경으로 올리면 안 된다
    ("env.nabla_api_token", None),
    ("env.notify_ops_url", None),           # 알림 채널이 소유한 이름(D182)
    ("env.pythonpath", None),
    ("bearer", None), ("oauth_tokens", None), (None, None),
])
def test_only_usable_key_names_come_back_from_fields(field, name):
    assert provider_keys.name_of(field) == name


def test_hydrate_fills_only_missing_names_and_marks_them_private(fake, clean_names, tmp_path, caplog):
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY"):
        provider_keys.put(name, SECRET + name.lower(), root=tmp_path)
    provider_keys._SUPPLIED.clear()
    os.environ["XAI_API_KEY"] = "from-the-shell"            # 셸이 정한 값은 덮지 않는다
    with caplog.at_level(logging.DEBUG):
        loaded = provider_keys.hydrate(root=tmp_path)
    assert sorted(loaded) == ["ANTHROPIC_API_KEY", "OPENAI_API_KEY"]
    assert os.environ["ANTHROPIC_API_KEY"] == SECRET + "anthropic_api_key"
    assert os.environ["XAI_API_KEY"] == "from-the-shell"
    assert provider_keys.supplied() == {"ANTHROPIC_API_KEY", "OPENAI_API_KEY"}
    # 자식 프로세스 환경에서는 벗겨진다(D117) — 이름 기록과 `*_API_KEY` 규칙 둘 다
    from backend.executor.adapters.cli_common import clean_env

    child = clean_env()
    assert "ANTHROPIC_API_KEY" not in child and "OPENAI_API_KEY" not in child
    assert env.is_nabla_env("ANTHROPIC_API_KEY")
    assert all(SECRET not in record.getMessage() for record in caplog.records)


def test_hydrate_survives_a_broken_keyring(fake, clean_names):
    fake.broken = True
    assert provider_keys.hydrate(environ={}) == []


def test_load_env_reads_the_dotenv_first_then_the_keyring(fake, clean_names, monkeypatch, tmp_path):
    """셸 > `.env` > 키링 — 먼저 있는 것이 이긴다. `.env` 가 없어도 키링은 읽힌다."""
    provider_keys.put("ANTHROPIC_API_KEY", "from-keyring", root=tmp_path)
    provider_keys.put("OPENAI_API_KEY", "from-keyring", root=tmp_path)
    (tmp_path / ".env").write_text("OPENAI_API_KEY=from-dotenv\n", encoding="utf-8")
    monkeypatch.setattr(env, "_loaded", False)
    env.load_env(tmp_path)
    assert os.environ["OPENAI_API_KEY"] == "from-dotenv"
    assert os.environ["ANTHROPIC_API_KEY"] == "from-keyring"

    monkeypatch.setattr(env, "_loaded", False)
    os.environ.pop("ANTHROPIC_API_KEY", None)
    os.environ.pop("OPENAI_API_KEY", None)
    (tmp_path / ".env").unlink()
    env.load_env(tmp_path)
    assert os.environ["ANTHROPIC_API_KEY"] == "from-keyring"


def test_load_env_never_fails_because_of_the_keyring(monkeypatch, tmp_path, caplog):
    def explode(**_kwargs):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(provider_keys, "hydrate", explode)
    monkeypatch.setattr(env, "_loaded", False)
    with caplog.at_level(logging.WARNING, logger="nabla.env"):
        env.load_env(tmp_path)                                  # 예외 없이 지나간다
    messages = [record.getMessage() for record in caplog.records]
    assert any("secure storage" in m for m in messages)
    assert all(SECRET not in m for m in messages)             # 예외의 문장은 로그에 싣지 않는다(종류 이름만)


def test_a_module_that_fails_to_load_is_read_as_not_ready(monkeypatch):
    def explode():
        raise RuntimeError("the keyring module could not load")

    monkeypatch.setattr(provider_keys, "_module", explode)
    assert provider_keys.hydrate(environ={}) == []
    assert provider_keys.stored() == set()


# ── MCP 토큰 — 키링의 `mcp` 칸, 프로세스 환경에 올리지 않는다 ─────────────────────────────

def test_mcp_tokens_live_in_their_own_app_and_are_never_loaded_into_the_process(fake, tmp_path):
    """MCP 토큰은 `mcp` 칸에 둔다 — `hydrate` 는 `api-keys` 칸만 읽으므로 기동이 환경에 올리지 않고, 출처 기억(`supplied`)에도 적지 않는다.
    값은 서버를 띄우기 직전에 `secret` 으로 하나씩 읽는다."""
    provider_keys.put("TRACKER_TOKEN", SECRET, root=tmp_path, app=provider_keys.MCP_APP)
    assert [call for call in fake.calls if call[0] == "put"] == [("put", "_provider", "mcp", "env.tracker_token")]
    assert "TRACKER_TOKEN" not in provider_keys.supplied()
    assert provider_keys.stored(root=tmp_path) == set()
    assert provider_keys.stored(root=tmp_path, app=provider_keys.MCP_APP) == {"TRACKER_TOKEN"}
    environ: dict = {}
    assert provider_keys.hydrate(root=tmp_path, environ=environ) == [] and environ == {}
    assert provider_keys.secret("TRACKER_TOKEN", root=tmp_path) == SECRET
    assert provider_keys.remove("TRACKER_TOKEN", root=tmp_path, app=provider_keys.MCP_APP) is True
    assert provider_keys.secret("TRACKER_TOKEN", root=tmp_path) is None


@pytest.mark.parametrize("flag, error", [("busy", provider_keys.Busy), ("broken", provider_keys.Unavailable)])
def test_reading_an_mcp_token_fails_loudly_when_the_keyring_cannot_answer(fake, tmp_path, flag, error):
    """있는지 모르는 채 토큰 없이 서버를 띄우지 않게 — 읽기 실패는 그대로 낸다(문장에 값이 없다)."""
    provider_keys.put("TRACKER_TOKEN", SECRET, root=tmp_path, app=provider_keys.MCP_APP)
    setattr(fake, flag, True)
    with pytest.raises(error) as caught:
        provider_keys.secret("TRACKER_TOKEN", root=tmp_path)
    assert SECRET not in str(caught.value) and caught.value.__context__ is None


def test_without_a_keyring_layer_there_is_no_mcp_token(monkeypatch):
    monkeypatch.setattr(provider_keys, "_module", lambda: None)
    assert provider_keys.secret("TRACKER_TOKEN") is None
    with pytest.raises(provider_keys.Unavailable):
        provider_keys.put("TRACKER_TOKEN", SECRET, app=provider_keys.MCP_APP)


def test_only_the_two_known_apps_are_used(fake):
    with pytest.raises(ValueError):
        provider_keys.put("TRACKER_TOKEN", SECRET, app="bearer")
    assert fake.calls == [] and provider_keys.stored(app="bearer") == set()



def test_publish_and_withdraw_change_the_value_and_its_source_together(fake, clean_names):
    """키링이 올린 값과 그 출처는 함께 생기고 함께 사라진다 — 셸이 정한 값은 예전처럼 셸의 것이다."""
    name, environ = "ANTHROPIC_API_KEY", {}
    provider_keys.publish(name, "keyring-value-not-real-wxyz", environ=environ)
    assert provider_keys.process_copy(name, environ=environ) == ("keyring-value-not-real-wxyz", True)
    provider_keys.withdraw(name, environ=environ)
    assert environ == {} and provider_keys.process_copy(name, environ=environ) == ("", False)
    assert provider_keys.process_copy(name, environ={name: "from-the-shell"}) == ("from-the-shell", False)


def test_a_withdraw_that_overlaps_a_publish_waits_for_it(fake, clean_names):
    """넣기가 출처를 적고 값을 올리는 사이에 끊기가 끼어들면 키링의 값이 출처 없이 남아 상태 읽기가 꼬리를 냈다(#293 리뷰) — 올리기 · 내리기 ·
    읽기가 한 잠금 안이라 끊기는 올리기가 끝나기를 기다리고, 끝나면 값도 출처도 없다. 값을 올리는 그 순간을 멈춰 겹침을 만든다(실제 스레드)."""
    name = "ANTHROPIC_API_KEY"
    entered, release = threading.Event(), threading.Event()

    class Paused(dict):
        def __setitem__(self, key, value):
            entered.set()                      # 출처는 적었고 값은 아직이다
            assert release.wait(10)
            super().__setitem__(key, value)

    environ, errors = Paused(), []

    def run(fn):
        try:
            fn()
        except BaseException as exc:  # noqa: BLE001 — 스레드의 실패를 시험으로 옮긴다
            errors.append(exc)

    publisher = threading.Thread(target=run, args=(lambda: provider_keys.publish(name, "keyring-value-not-real-wxyz", environ=environ),))
    publisher.start()
    assert entered.wait(10)
    withdrawer = threading.Thread(target=run, args=(lambda: provider_keys.withdraw(name, environ=environ),))
    withdrawer.start()
    withdrawer.join(0.3)
    assert withdrawer.is_alive()               # 올리기가 끝나기를 기다린다
    release.set()
    publisher.join(10)
    withdrawer.join(10)
    assert not publisher.is_alive() and not withdrawer.is_alive() and errors == []
    assert dict(environ) == {} and provider_keys.process_copy(name, environ=environ) == ("", False)


def test_hydrate_records_the_source_before_the_value_reaches_the_environment(fake, clean_names, tmp_path):
    """`process_copy` 가 기대는 차례 — 출처 기억이 값보다 먼저다. 값이 환경에 닿는 순간 이미 키링이 올린 값으로 읽힌다."""
    provider_keys.put("ANTHROPIC_API_KEY", SECRET, root=tmp_path)
    provider_keys._SUPPLIED.clear()
    seen = []

    class Target(dict):
        def __setitem__(self, key, value):
            seen.append(key in provider_keys._SUPPLIED)
            super().__setitem__(key, value)

    assert provider_keys.hydrate(root=tmp_path, environ=Target()) == ["ANTHROPIC_API_KEY"]
    assert seen == [True]
