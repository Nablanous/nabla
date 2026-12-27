"""앱 비밀의 OS 키링 저장소(`backend/app_secrets.py`) — 함수 계약 · 열쇠 꼴 · 나눠 담기 · 색인 · 잠금 · 백엔드 허용 목록 · 라이브러리 고정.

agent-apps-gallery PRD §6.1 · §6.2 · §7(MK2 의 함수 계약)과 §8 의 끝난 조건을 잰다. 실제 OS 키링은 만지지 않는다 — conftest 의 봉인
(`_hermetic_keyring`)이 `app_secrets._load_backend` 를 메모리 가짜(`fake_keyring`)로 바꾸고 실제 백엔드의 읽기 · 쓰기 · 지우기를 막는다.
허용 목록 · 고정 시험은 백엔드 객체를 만들기만 하고 그 메서드를 부르지 않으며, 라이브러리의 동작은 소스(디스크의 파일)로 읽는다.
자식 프로세스를 띄우는 시험은 `PYTHON_KEYRING_BACKEND` 를 허용 목록 밖의 백엔드로 늘 정해 준다 — 실제 저장소로 가는 길이 없다.
"""
from __future__ import annotations

import ast
import asyncio
import errno
import importlib
import importlib.metadata
import inspect
import json
import logging
import os
import re
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from _paths import REPO_ROOT
from backend import app_secrets, filelock
from backend.app_secrets import APP_CLIENT, APP_PROVIDER, LockNotHeld, SecureStorageUnavailable

# 어느 id · 칸 꼴에도 맞지 않는 표지(대문자 · 빗금 · 빈칸) — 문장 · 로그에 이 글이 나오면 입력이 샌 것이다.
CANARY = "Canary/Secret 3f9a"
WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager backend")


@pytest.fixture
def root(tmp_path):
    return tmp_path / "data-root"


def _head(root, agent_id, app_id, field):
    return f"nabla:{app_secrets.root_id(root)}:{agent_id}:{app_id}:{field}"


def _index(root, agent_id, slot="a"):
    """색인의 한 판(`a` · `b`)의 머리 — 두 판은 같은 목록의 사본이다."""
    return f"nabla:{app_secrets.root_id(root)}:{agent_id}:_index.{slot}"


def _index_prefix(root, agent_id):
    return f"nabla:{app_secrets.root_id(root)}:{agent_id}:_index."


def _stored(fake, target):
    found = fake.entries.get(target.lower())
    return found[2] if found else None


def _drop(fake, target):
    fake.entries.pop(target.lower(), None)


def _plant(fake, target, text):
    fake.entries[target.lower()] = (target, "nabla", text)


class _Holder:
    """잠금을 쥐고 부르는 쪽 — 백엔드 바탕의 `commit_secret` · `close` 가 그렇게 부른다(PRD §6.2). 시험의 쓰기 · 지우기는 이것을 지난다:
    `locked.put(...)` 은 `with app_secrets.lock(agent): app_secrets.put(...)` 이다."""

    def __getattr__(self, name):
        operation = getattr(app_secrets, name)

        def call(agent_id, *args, root=None, **kwargs):
            with app_secrets.lock(agent_id, root=root):
                return operation(agent_id, *args, root=root, **kwargs)

        return call


locked = _Holder()


# ── 함수 계약(PRD §7) ────────────────────────────────────────────────────

_EMPTY = inspect.Parameter.empty
_POS = "POSITIONAL_OR_KEYWORD"
_KW = "KEYWORD_ONLY"
CONTRACT = {
    "put": ([("agent_id", _POS, _EMPTY), ("app_id", _POS, _EMPTY), ("field", _POS, _EMPTY), ("value", _POS, _EMPTY),
             ("root", _KW, None)], "None"),
    "get": ([("agent_id", _POS, _EMPTY), ("app_id", _POS, _EMPTY), ("field", _POS, _EMPTY), ("root", _KW, None)],
            "Optional[str]"),
    "has": ([("agent_id", _POS, _EMPTY), ("app_id", _POS, _EMPTY), ("field", _POS, _EMPTY), ("root", _KW, None)], "bool"),
    "get_at_root_id": ([("root_id", _POS, _EMPTY), ("agent_id", _POS, _EMPTY), ("app_id", _POS, _EMPTY), ("field", _POS, _EMPTY)],
                       "Optional[str]"),
    "delete": ([("agent_id", _POS, _EMPTY), ("app_id", _POS, _EMPTY), ("field", _POS, _EMPTY), ("root", _KW, None)], "bool"),
    "delete_all": ([("agent_id", _POS, _EMPTY), ("app_id", _POS, _EMPTY), ("root", _KW, None)], "int"),
    "delete_agent": ([("agent_id", _POS, _EMPTY), ("root", _KW, None)], "int"),
    "fields": ([("agent_id", _POS, _EMPTY), ("app_id", _POS, _EMPTY), ("root", _KW, None)], "list[str]"),
    "apps": ([("agent_id", _POS, _EMPTY), ("root", _KW, None)], "list[str]"),
    "lock": ([("agent_id", _POS, _EMPTY), ("root", _KW, None), ("timeout", _KW, None)], "Iterator[None]"),
    "held": ([("agent_id", _POS, _EMPTY), ("root", _KW, None)], "bool"),
    "root_id": ([("root", _POS, None)], "str"),
    "root_path": ([("root", _POS, None)], "Path"),
    "locks_dir": ([("root", _POS, _EMPTY)], "Path"),
    "available": ([], "bool"),
    "backend_name": ([], "Optional[str]"),
    "header_field": ([("name", _POS, _EMPTY)], "str"),
    "env_field": ([("name", _POS, _EMPTY)], "str"),
}


def _declared_signature(name):
    """모듈 소스에 선언된 시그니처 — 봉인이 바꿔 끼운 함수(`locks_dir`)도 선언 그대로 잰다."""
    for node in ast.parse(Path(app_secrets.__file__).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            args = node.args
            assert not args.posonlyargs and args.vararg is None and args.kwarg is None
            positional = [None] * (len(args.args) - len(args.defaults)) + list(args.defaults)
            params = [(a.arg, _POS, _EMPTY if d is None else ast.literal_eval(d)) for a, d in zip(args.args, positional)]
            params += [(a.arg, _KW, _EMPTY if d is None else ast.literal_eval(d)) for a, d in zip(args.kwonlyargs, args.kw_defaults)]
            return params, ast.unparse(node.returns) if node.returns else None
    raise AssertionError(f"{name} is not declared in backend/app_secrets.py")


@pytest.mark.parametrize("name", sorted(CONTRACT))
def test_the_function_contract_is_locked(name):
    params, returns = CONTRACT[name]
    assert _declared_signature(name) == (params, returns)
    live = getattr(app_secrets, name)
    if live.__module__ == app_secrets.__name__:   # 봉인이 바꾸지 않은 것은 실제 객체도 같다
        sig = inspect.signature(live)
        assert [(p.name, p.kind.name, p.default) for p in sig.parameters.values()] == params
        assert sig.return_annotation == returns


def test_the_shared_names_are_fixed():
    assert app_secrets.APP_CLIENT == "_client"
    assert app_secrets.APP_PROVIDER == "_provider"   # Settings › Connections 의 키(`provider_keys`)가 이 이름으로 찾는다
    assert app_secrets.APP_PLATFORM == "_platform"   # 내장 Del 의 신원 열쇠(D589) — 로스터 편 `del` 과 섞이지 않는 자리
    assert app_secrets.APP_IDENTITY == "_identity"   # 신원 열쇠의 앱 칸(D589) — 카탈로그 · Custom 앱 id 는 글자로 시작한다
    assert app_secrets.FIELD_BEARER == "bearer"
    assert app_secrets.FIELD_OAUTH_TOKENS == "oauth_tokens"
    assert app_secrets.FIELD_OAUTH_CLIENT == "oauth_client"
    assert app_secrets.KNOWN_FIELDS == ("bearer", "oauth_tokens", "oauth_client")
    assert app_secrets.UNAVAILABLE_MESSAGE == "Secure storage is not available on this computer"
    assert app_secrets.LOCK_MESSAGE == "App secrets can be changed only inside app_secrets.lock"
    assert app_secrets.PREFIX == "nabla"
    assert issubclass(SecureStorageUnavailable, RuntimeError)
    assert str(SecureStorageUnavailable()) == app_secrets.UNAVAILABLE_MESSAGE
    assert issubclass(LockNotHeld, RuntimeError) and not issubclass(LockNotHeld, SecureStorageUnavailable)
    assert str(LockNotHeld()) == app_secrets.LOCK_MESSAGE


def test_custom_secret_field_names_are_lowercase_and_colon_free():
    assert app_secrets.header_field("Authorization") == "header.authorization"
    assert app_secrets.header_field("X-Api-Key") == "header.x-api-key"
    assert app_secrets.header_field("X_Api.Key") == "header.x_api.key"   # 밑줄 · 점도 머리 이름 글자다(RFC 9110 의 token)
    assert app_secrets.env_field("API_KEY") == "env.api_key"
    assert app_secrets.env_field("_TOKEN2") == "env._token2"
    for field in ("header.authorization", "header.x-api-key", "header.x_api.key", "env.api_key", "env._token2"):
        assert app_secrets._FIELD_RE.fullmatch(field)
    for bad in ("", "Bad:Name", "with space", "x" * 64, "-lead", "_lead", ".lead", "a!b", "a#b"):
        with pytest.raises(ValueError):
            app_secrets.header_field(bad)
    for bad in ("", "BAD-NAME", "1LEAD", "A:B", "X" * 65):
        with pytest.raises(ValueError):
            app_secrets.env_field(bad)


# ── 열쇠의 꼴 ─────────────────────────────────────────────────────────────

def test_a_short_value_is_one_head_and_one_chunk_under_the_named_key(fake_keyring, root):
    locked.put("claude", "linear", "bearer", "tok-123", root=root)
    head = _head(root, "claude", "linear", "bearer")
    index, mirror = _index(root, "claude", "a"), _index(root, "claude", "b")
    assert fake_keyring.targets() == sorted([head, head + ":1", index, index + ":1", mirror, mirror + ":1"])
    assert {user for _target, user, _value in fake_keyring.entries.values()} == {"nabla"}
    head_doc = json.loads(_stored(fake_keyring, head))
    assert set(head_doc) == {"v", "n", "fp"} and head_doc["v"] == 1 and head_doc["n"] == 1
    assert re.fullmatch(r"[0-9a-f]{32}", head_doc["fp"])
    assert "tok-123" not in _stored(fake_keyring, head)
    assert _stored(fake_keyring, head + ":1") == "tok-123"
    assert json.loads(_stored(fake_keyring, index + ":1")) == {"v": 1, "seq": 1, "apps": {"linear": ["bearer"]}}
    assert _stored(fake_keyring, mirror + ":1") == _stored(fake_keyring, index + ":1")   # 두 판은 같은 목록의 사본이다
    assert app_secrets.get("claude", "linear", "bearer", root=root) == "tok-123"
    assert app_secrets.has("claude", "linear", "bearer", root=root) is True


def test_missing_values_read_as_missing(fake_keyring, root):
    assert app_secrets.get("claude", "linear", "bearer", root=root) is None
    assert app_secrets.has("claude", "linear", "bearer", root=root) is False
    assert locked.delete("claude", "linear", "bearer", root=root) is False
    assert app_secrets.fields("claude", "linear", root=root) == []
    assert app_secrets.apps("claude", root=root) == []
    assert locked.delete_all("claude", "linear", root=root) == 0
    assert locked.delete_agent("claude", root=root) == 0
    assert fake_keyring.targets() == []


# ── 나눠 담기 — Credential Manager 의 2,560 바이트 ─────────────────────────────

def test_the_fake_keyring_refuses_one_entry_over_the_credential_manager_limit(fake_keyring):
    from keyring.errors import PasswordSetError

    fake_keyring.set_password("probe-target", "nabla", "a" * 1280)   # UTF-16 으로 꼭 2,560 바이트
    with pytest.raises(PasswordSetError):
        fake_keyring.set_password("probe-target-2", "nabla", "a" * 1281)


@pytest.mark.parametrize("value, chunks", [
    ("a" * 1000, 1),
    ("a" * 1001, 2),
    ("a" * 1280, 2),            # UTF-16 으로 2,560 바이트 — 한 항목의 한도와 같다
    ("a" * 1281, 2),
    ("a" * 3000, 3),
    ("\U0001F600" * 500, 1),    # U+FFFF 위 글자는 UTF-16 으로 2 단위다
    ("\U0001F600" * 501, 2),
    ("a" * 999 + "\U0001F600", 2),
    ("가" * 2500, 3),
], ids=["1000", "1001", "1280", "1281", "3000", "emoji-500", "emoji-501", "999+emoji", "hangul-2500"])
def test_values_are_split_into_chunks_that_fit_credential_manager(fake_keyring, root, value, chunks):
    locked.put("claude", "notion", "oauth_tokens", value, root=root)
    head = _head(root, "claude", "notion", "oauth_tokens")
    stored = [_stored(fake_keyring, f"{head}:{i}") for i in range(1, chunks + 1)]
    assert None not in stored
    assert _stored(fake_keyring, f"{head}:{chunks + 1}") is None
    assert json.loads(_stored(fake_keyring, head))["n"] == chunks
    for part in stored:
        assert len(part.encode("utf-16-le")) <= 2000
        part.encode("utf-8")   # 글자 가운데에서 자르지 않았다(짝 없는 서로게이트가 없다)
    assert "".join(stored) == value
    for _target, _user, text in fake_keyring.entries.values():
        assert len(text.encode("utf-16-le")) <= fake_keyring.BLOB_LIMIT
    assert app_secrets.get("claude", "notion", "oauth_tokens", root=root) == value


def test_a_value_over_2560_bytes_round_trips(fake_keyring, root):
    value = "eyJ" + "J" * 4000   # 긴 JWT 꼴 — UTF-16 으로 8 KB 넘게
    assert len(value.encode("utf-16-le")) > 2560
    locked.put("claude", "supabase", "oauth_tokens", value, root=root)
    head = _head(root, "claude", "supabase", "oauth_tokens")
    assert json.loads(_stored(fake_keyring, head))["n"] >= 2
    assert app_secrets.get("claude", "supabase", "oauth_tokens", root=root) == value


def test_the_size_limit_is_32_kib_of_utf8(fake_keyring, root):
    locked.put("claude", "notion", "oauth_tokens", "a" * 32768, root=root)
    assert app_secrets.get("claude", "notion", "oauth_tokens", root=root) == "a" * 32768
    locked.put("claude", "notion", "oauth_tokens", "가" * 10922, root=root)   # 32,766 바이트
    assert app_secrets.get("claude", "notion", "oauth_tokens", root=root) == "가" * 10922
    with pytest.raises(ValueError):
        locked.put("claude", "notion", "oauth_tokens", "a" * 32769, root=root)


# ── 덮어쓰기는 옛 값을 남기지 않는다 ─────────────────────────────────────────

def test_the_fake_keyring_moves_an_overwritten_value_like_the_windows_backend(fake_keyring):
    # 아래 시험이 뜻이 있으려면 가짜가 keyring 의 WinVaultKeyring 처럼 앞 값을 `<user>@<대상>` 으로 옮겨야 한다.
    fake_keyring.set_password("probe-target", "nabla", "first")
    fake_keyring.set_password("probe-target", "nabla", "second")
    assert _stored(fake_keyring, "nabla@probe-target") == "first"


def test_overwriting_leaves_no_stale_copy_of_the_old_value(fake_keyring, root):
    locked.put("claude", "github", "bearer", "old-" + "x" * 2500, root=root)   # 세 조각
    locked.put("claude", "github", "bearer", "new-value", root=root)           # 한 조각
    head = _head(root, "claude", "github", "bearer")
    targets = fake_keyring.targets()
    assert not [t for t in targets if "@" in t]
    assert f"{head}:2" not in targets and f"{head}:3" not in targets
    assert not any("old-" in text for _target, _user, text in fake_keyring.entries.values())
    assert app_secrets.get("claude", "github", "bearer", root=root) == "new-value"


def test_garbage_chunks_above_a_value_are_swept(fake_keyring, root):
    locked.put("claude", "github", "bearer", "g" * 1500, root=root)   # 두 조각
    head = _head(root, "claude", "github", "bearer")
    _plant(fake_keyring, f"{head}:3", "left-over-3")
    _plant(fake_keyring, f"{head}:4", "left-over-4")
    locked.put("claude", "github", "bearer", "short", root=root)
    assert [t for t in fake_keyring.targets() if t.startswith(head)] == [head, f"{head}:1"]
    assert app_secrets.get("claude", "github", "bearer", root=root) == "short"


def test_a_delete_finds_chunks_even_without_a_head(fake_keyring, root):
    head = _head(root, "claude", "github", "bearer")
    _plant(fake_keyring, f"{head}:1", "orphan-1")
    _plant(fake_keyring, f"{head}:2", "orphan-2")
    assert locked.delete("claude", "github", "bearer", root=root) is True
    assert not [t for t in fake_keyring.targets() if t.startswith(head)]


# ── 쓰는 순서 · 지우는 순서 ──────────────────────────────────────────────────

def test_a_write_puts_the_index_first_then_chunks_upward_then_the_head(fake_keyring, root):
    head = _head(root, "claude", "notion", "oauth_tokens")
    index = _index_prefix(root, "claude")
    locked.put("claude", "notion", "oauth_tokens", "w" * 2500, root=root)   # 새 칸, 세 조각
    sets = [target for op, target in fake_keyring.calls if op == "set"]
    assert [t for t in sets if t.startswith(head)] == [f"{head}:1", f"{head}:2", f"{head}:3", head]
    last_index_write = max(i for i, t in enumerate(sets) if t.startswith(index))
    assert last_index_write < sets.index(f"{head}:1")


def test_a_delete_drops_the_head_first_then_chunks_downward_then_the_index(fake_keyring, root):
    head = _head(root, "claude", "notion", "oauth_tokens")
    index = _index_prefix(root, "claude")
    locked.put("claude", "notion", "oauth_tokens", "w" * 2500, root=root)
    fake_keyring.calls.clear()
    assert locked.delete("claude", "notion", "oauth_tokens", root=root) is True
    calls = fake_keyring.calls
    value_deletes = [t for op, t in calls if op == "delete" and t.startswith(head)]
    assert value_deletes == [head, f"{head}:3", f"{head}:2", f"{head}:1"]
    last_value_delete = max(i for i, (op, t) in enumerate(calls) if op == "delete" and t.startswith(head))
    first_index_change = min(i for i, (op, t) in enumerate(calls) if op in ("set", "delete") and t.startswith(index))
    assert first_index_change > last_value_delete
    assert fake_keyring.targets() == []


# ── 쓰다 끊긴 값은 없는 것 ────────────────────────────────────────────────────

def _three_chunk_value(fake_keyring, root):
    locked.put("claude", "linear", "oauth_tokens", "t" * 2500, root=root)
    return _head(root, "claude", "linear", "oauth_tokens")


def test_a_missing_chunk_reads_as_missing(fake_keyring, root, caplog):
    head = _three_chunk_value(fake_keyring, root)
    _drop(fake_keyring, f"{head}:2")
    with caplog.at_level(logging.WARNING, logger="nabla.app_secrets"):
        assert app_secrets.get("claude", "linear", "oauth_tokens", root=root) is None
        assert app_secrets.has("claude", "linear", "oauth_tokens", root=root) is False
    assert "could not be read in full" in caplog.text
    assert "claude" not in caplog.text and app_secrets.root_id(root) not in caplog.text


def test_an_edited_chunk_reads_as_missing(fake_keyring, root):
    head = _three_chunk_value(fake_keyring, root)
    _plant(fake_keyring, f"{head}:1", "u" * 1000)   # 같은 길이 다른 글 — 지문이 안 맞는다
    assert app_secrets.get("claude", "linear", "oauth_tokens", root=root) is None


@pytest.mark.parametrize("head_text", [
    "not json",
    "[]",
    '{"v":2,"n":1,"fp":"' + "0" * 32 + '"}',
    '{"v":1,"n":0,"fp":"' + "0" * 32 + '"}',
    '{"v":1,"n":65,"fp":"' + "0" * 32 + '"}',
    '{"v":1,"n":true,"fp":"' + "0" * 32 + '"}',
    '{"v":1,"n":"1","fp":"' + "0" * 32 + '"}',
    '{"v":1,"n":1,"fp":"XYZ"}',
    '{"v":1,"n":1}',
], ids=["text", "list", "v2", "n0", "n65", "n-bool", "n-str", "fp-bad", "fp-missing"])
def test_a_bad_head_reads_as_missing(fake_keyring, root, head_text):
    head = _three_chunk_value(fake_keyring, root)
    _plant(fake_keyring, head, head_text)
    assert app_secrets.get("claude", "linear", "oauth_tokens", root=root) is None


def test_a_new_put_repairs_a_torn_value(fake_keyring, root):
    head = _three_chunk_value(fake_keyring, root)
    _drop(fake_keyring, f"{head}:3")
    locked.put("claude", "linear", "oauth_tokens", "fresh-" + "f" * 1200, root=root)
    assert app_secrets.get("claude", "linear", "oauth_tokens", root=root) == "fresh-" + "f" * 1200
    assert [t for t in fake_keyring.targets() if t.startswith(head)] == [head, f"{head}:1", f"{head}:2"]


def _value_entries(fake, head):
    """값 하나의 항목(머리 · 조각) 이름들(정렬) — 값은 돌려주지 않는다."""
    return [t for t in fake.targets() if t.lower() == head.lower() or t.lower().startswith(head.lower() + ":")]


def _deleting(op, root):
    return {"delete": lambda: locked.delete("claude", "linear", "oauth_tokens", root=root),
            "delete_all": lambda: locked.delete_all("claude", "linear", root=root),
            "delete_agent": lambda: locked.delete_agent("claude", root=root)}[op]


@pytest.mark.parametrize("op", ["delete", "delete_all", "delete_agent"])
def test_chunks_above_a_gap_are_deleted_after_a_torn_overwrite_and_a_torn_delete(fake_keyring, root, op):
    # 독립 검토의 재현(키링 실패 둘만으로) — 세 조각짜리 값을 덮어쓰다 첫 조각 쓰기가 거절되면(`_raw_set` 이 먼저 지운 뒤라) 첫 자리가
    # 비고, 이어서 지우다 셋째 조각 지우기가 거절되면 머리는 이미 지운 뒤라 둘째 · 셋째 조각만 남는다. 예전에는 머리를 잃은 값의 조각을
    # 첫 자리부터 이어서만 찾아, 다시 한 지우기가 그 조각을 못 찾은 채 성공을 돌려주고 색인에서 그 칸을 뺐다 — 토큰의 조각이 키링에
    # 영영 남았다. 이제 지우기는 64 번째 자리까지 있는 조각을 모두 지운다.
    head = _head(root, "claude", "linear", "oauth_tokens")
    locked.put("claude", "linear", "oauth_tokens", "token-" + "t" * 2500, root=root)   # 세 조각
    switch = _failing_sets(fake_keyring, lambda t: t.lower() == f"{head}:1".lower())
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "linear", "oauth_tokens", "token-new", root=root)
    switch.clear()
    refusing = {"on"}
    _macos_shaped(fake_keyring, denied=lambda t: bool(refusing) and t.lower() == f"{head}:3".lower())
    with pytest.raises(SecureStorageUnavailable):
        locked.delete_all("claude", "linear", root=root)
    refusing.clear()
    assert _value_entries(fake_keyring, head) == [f"{head}:2", f"{head}:3"]   # 머리도 첫 조각도 없다
    removed = _deleting(op, root)()
    assert _value_entries(fake_keyring, head) == [], f"{op} returned {removed} while chunks of the token stayed stored"
    assert removed in (True, 1)


@pytest.mark.parametrize("op", ["delete", "delete_all", "delete_agent", "overwrite"])
def test_chunks_above_a_gap_are_found_after_two_failed_puts(fake_keyring, root, op):
    # 독립 검토의 재현(키링 실패 둘만으로) — 세 조각짜리 값의 머리 쓰기가 거절되면 머리 없이 세 조각이 남고, 이어서 두 조각짜리 값을
    # 쓰다 둘째 조각 쓰기가 거절되면 둘째 자리가 비어 첫 값의 셋째 조각이 그 위에 남는다. 예전에는 다시 한 지우기가 첫 조각만 지우고
    # 성공을 돌려줬고, 실패 없는 덮어쓰기도 새 값을 온전히 쓴 뒤 그 조각을 남겼다.
    head = _head(root, "claude", "linear", "oauth_tokens")
    for target, value in ((head, "token-" + "t" * 2500), (f"{head}:2", "token-" + "u" * 1500)):
        switch = _failing_sets(fake_keyring, lambda t, target=target: t.lower() == target.lower())
        with pytest.raises(SecureStorageUnavailable):
            locked.put("claude", "linear", "oauth_tokens", value, root=root)
        switch.clear()
    assert _value_entries(fake_keyring, head) == [f"{head}:1", f"{head}:3"]
    if op == "overwrite":
        locked.put("claude", "linear", "oauth_tokens", "token-final", root=root)   # 한 조각
        assert app_secrets.get("claude", "linear", "oauth_tokens", root=root) == "token-final"
        assert _value_entries(fake_keyring, head) == [head, f"{head}:1"]   # 옛 셋째 조각은 남지 않는다
    else:
        removed = _deleting(op, root)()
        assert _value_entries(fake_keyring, head) == [], f"{op} returned {removed} while chunks of the token stayed stored"


# ── 색인 ─────────────────────────────────────────────────────────────────

def test_the_index_lists_names_never_values(fake_keyring, root):
    values = {"bearer": "wiki-key-value", app_secrets.header_field("Authorization"): "Bearer wiki-header-value",
              app_secrets.env_field("API_KEY"): "wiki-env-value"}
    for field, value in values.items():
        locked.put("claude", "wiki", field, value, root=root)
    locked.put("claude", "linear", "oauth_tokens", "linear-token-value", root=root)
    assert app_secrets.fields("claude", "wiki", root=root) == ["bearer", "env.api_key", "header.authorization"]
    assert app_secrets.fields("claude", "linear", root=root) == ["oauth_tokens"]
    assert app_secrets.apps("claude", root=root) == ["linear", "wiki"]
    index = _index_prefix(root, "claude")
    index_text = "".join(_stored(fake_keyring, t) for t in fake_keyring.targets() if t.startswith(index))
    assert index_text   # 대조군 — 두 판을 다 모았다
    for value in [*values.values(), "linear-token-value"]:
        assert value not in index_text
    for field, value in values.items():
        assert app_secrets.get("claude", "wiki", field, root=root) == value


def test_deleting_a_field_updates_the_index(fake_keyring, root):
    locked.put("claude", "wiki", "bearer", "k1", root=root)
    locked.put("claude", "wiki", app_secrets.env_field("API_KEY"), "k2", root=root)
    assert locked.delete("claude", "wiki", "bearer", root=root) is True
    assert app_secrets.fields("claude", "wiki", root=root) == ["env.api_key"]
    assert locked.delete("claude", "wiki", "env.api_key", root=root) is True
    assert app_secrets.fields("claude", "wiki", root=root) == []
    assert app_secrets.apps("claude", root=root) == []
    assert fake_keyring.targets() == []


def test_delete_all_counts_what_it_removed(fake_keyring, root):
    locked.put("claude", "wiki", "bearer", "k1", root=root)
    locked.put("claude", "wiki", app_secrets.header_field("X-Team-Token"), "k2" * 2000, root=root)
    locked.put("claude", "linear", "bearer", "other-app", root=root)
    assert locked.delete_all("claude", "wiki", root=root) == 2
    assert locked.delete_all("claude", "wiki", root=root) == 0
    assert app_secrets.fields("claude", "wiki", root=root) == []
    assert app_secrets.apps("claude", root=root) == ["linear"]
    assert app_secrets.get("claude", "linear", "bearer", root=root) == "other-app"
    assert not [t for t in fake_keyring.targets() if ":wiki:" in t]


def test_delete_all_without_an_index_still_removes_the_known_fields(fake_keyring, root):
    for field in ("bearer", "oauth_tokens", "oauth_client"):
        locked.put("claude", "slack", field, f"{field}-value", root=root)
    custom = app_secrets.header_field("X-Custom")
    locked.put("claude", "slack", custom, "custom-value", root=root)
    index = _index_prefix(root, "claude")
    for target in [t for t in fake_keyring.targets() if t.startswith(index)]:   # 두 판을 다
        _drop(fake_keyring, target)
    assert locked.delete_all("claude", "slack", root=root) == 3
    for field in ("bearer", "oauth_tokens", "oauth_client"):
        assert app_secrets.has("claude", "slack", field, root=root) is False
    # 색인을 잃은 Custom 칸은 이름을 알 길이 없다 — 알려진 칸만 한 번 더 지운다는 것이 계약이다.
    assert app_secrets.get("claude", "slack", custom, root=root) == "custom-value"


def test_app_client_is_its_own_slot(fake_keyring, root):
    locked.put(APP_CLIENT, "slack", app_secrets.FIELD_OAUTH_CLIENT, '{"client_id":"abc"}', root=root)
    assert _head(root, "_client", "slack", "oauth_client") in fake_keyring.targets()
    assert app_secrets.get(APP_CLIENT, "slack", "oauth_client", root=root) == '{"client_id":"abc"}'
    assert app_secrets.apps(APP_CLIENT, root=root) == ["slack"]
    assert app_secrets.fields(APP_CLIENT, "slack", root=root) == ["oauth_client"]
    assert locked.delete_all(APP_CLIENT, "slack", root=root) == 1
    assert fake_keyring.targets() == []


def test_app_provider_is_its_own_slot_under_the_same_lock_rule(fake_keyring, root):
    """`APP_PROVIDER`(`_provider`) — Settings › Connections 의 API 키 · MCP 토큰 자리(`backend.provider_keys`, 앱 칸 `api-keys` · `mcp`). `_client`
    처럼 받고, 쓰기 · 지우기는 그 잠금(`secrets-_provider.lock`) 안에서만 된다(#219 — 잠금 없이 쓰던 넣기 · 끊기가 늘 503 이었다)."""
    key, token = app_secrets.env_field("OPENAI_API_KEY"), app_secrets.env_field("TRACKER_TOKEN")
    with pytest.raises(LockNotHeld):
        app_secrets.put(APP_PROVIDER, "api-keys", key, "provider-key", root=root)
    assert fake_keyring.calls == []
    locked.put(APP_PROVIDER, "api-keys", key, "provider-key", root=root)
    locked.put(APP_PROVIDER, "mcp", token, "provider-token", root=root)
    locked.put("claude", "linear", "bearer", "c-linear", root=root)
    assert _head(root, "_provider", "api-keys", "env.openai_api_key") in fake_keyring.targets()
    assert (app_secrets.locks_dir(root) / "secrets-_provider.lock").is_file()
    assert app_secrets.get(APP_PROVIDER, "api-keys", key, root=root) == "provider-key"
    assert app_secrets.apps(APP_PROVIDER, root=root) == ["api-keys", "mcp"]
    assert app_secrets.fields(APP_PROVIDER, "mcp", root=root) == ["env.tracker_token"]
    assert locked.delete_agent("claude", root=root) == 1                      # 다른 에이전트를 지워도 남는다
    assert app_secrets.get(APP_PROVIDER, "mcp", token, root=root) == "provider-token"
    with pytest.raises(LockNotHeld):
        app_secrets.delete(APP_PROVIDER, "api-keys", key, root=root)
    with app_secrets.lock(APP_PROVIDER, root=root):                            # 지우고 다시 읽는 확인을 한 잠금 안에서(다시 들어간다)
        assert app_secrets.delete(APP_PROVIDER, "api-keys", key, root=root) is True
        assert app_secrets.has(APP_PROVIDER, "api-keys", key, root=root) is False
    assert locked.delete_all(APP_PROVIDER, "mcp", root=root) == 1
    assert fake_keyring.targets() == []


@pytest.mark.parametrize("agent_id", ["_providers", "_Provider", "__provider", "_clients", "_index", "_other", "_platforms", "_identity"])
def test_only_the_three_reserved_names_start_with_an_underscore(fake_keyring, root, agent_id):
    """예약 이름은 `_client` · `_provider` · `_platform` 셋뿐이다 — 밑줄로 시작하는 다른 이름(닮은 철자 · 앱 칸의 예약 이름 포함)은 읽기 · 잠금 · 쓰기
    모두 `ValueError` 이고 키링도 잠금 파일도 만지지 않는다."""
    for call in (lambda: app_secrets.get(agent_id, "api-keys", "bearer", root=root),
                 lambda: app_secrets.held(agent_id, root=root),
                 lambda: locked.put(agent_id, "api-keys", "bearer", "v", root=root)):
        with pytest.raises(ValueError):
            call()
    assert fake_keyring.calls == [] and not root.exists()


def test_delete_agent_removes_every_entry_of_that_agent_only(fake_keyring, root):
    locked.put("claude", "linear", "bearer", "c-linear", root=root)
    locked.put("claude", "wiki", app_secrets.header_field("Authorization"), "c-wiki-" + "h" * 2500, root=root)
    locked.put("claude", "wiki", app_secrets.env_field("API_KEY"), "c-wiki-env", root=root)
    locked.put("claude", "notion", "oauth_tokens", "c-notion", root=root)
    locked.put("codex", "linear", "bearer", "x-linear", root=root)
    locked.put(APP_CLIENT, "slack", "oauth_client", "slack-client", root=root)
    assert locked.delete_agent("claude", root=root) == 4
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]
    assert app_secrets.apps("claude", root=root) == []
    assert app_secrets.get("codex", "linear", "bearer", root=root) == "x-linear"
    assert app_secrets.get(APP_CLIENT, "slack", "oauth_client", root=root) == "slack-client"
    assert locked.delete_agent("claude", root=root) == 0


# ── 신원 열쇠의 예약 칸(D589) ─────────────────────────────────────────────

def test_the_identity_app_slot_is_reserved_and_survives_disconnecting_an_app(fake_keyring, root):
    """`_identity` 는 앱 칸의 예약 이름이다 — 색인에 그대로 적히고, 같은 에이전트의 앱을 끊는 `delete_all` 은 그 칸을 지우지 않는다.
    밑줄로 시작하는 다른 앱 이름은 받지 않는다(카탈로그 · Custom 앱 id 는 글자로 시작한다)."""
    identity = app_secrets.APP_IDENTITY
    locked.put("claude", identity, "nostr.1", "identity-value", root=root)
    locked.put("claude", "nostr", "bearer", "custom-app-token", root=root)       # 사람이 `nostr` 라는 Custom 앱을 더했다
    assert app_secrets.apps("claude", root=root) == [identity, "nostr"]
    assert app_secrets.fields("claude", identity, root=root) == ["nostr.1"]
    assert locked.delete_all("claude", "nostr", root=root) == 1                  # 그 앱을 끊어도
    assert app_secrets.get("claude", identity, "nostr.1", root=root) == "identity-value"   # 신원 칸은 남는다
    for bad in ("_identities", "_Identity", "__identity", "_provider", "_other"):
        with pytest.raises(ValueError):
            app_secrets.get("claude", bad, "nostr.1", root=root)


def test_the_platform_scope_keeps_del_apart_from_a_roster_agent_named_del(fake_keyring, root):
    locked.put(app_secrets.APP_PLATFORM, app_secrets.APP_IDENTITY, "del.nostr.1", "platform-value", root=root)
    locked.put("del", app_secrets.APP_IDENTITY, "nostr.1", "roster-value", root=root)
    assert app_secrets.get(app_secrets.APP_PLATFORM, app_secrets.APP_IDENTITY, "del.nostr.1", root=root) == "platform-value"
    assert app_secrets.get("del", app_secrets.APP_IDENTITY, "nostr.1", root=root) == "roster-value"
    assert locked.delete_agent("del", root=root) == 1
    assert app_secrets.get(app_secrets.APP_PLATFORM, app_secrets.APP_IDENTITY, "del.nostr.1", root=root) == "platform-value"


def test_get_at_root_id_reads_another_roots_slot_and_never_writes(fake_keyring, root, tmp_path):
    """옮긴 데이터 뿌리의 칸은 그 뿌리의 `root_id` 로 읽기만 한다 — 잠금을 잡지 않고(그 뿌리의 경로를 모른다) 키링에 쓰거나 지우지 않는다."""
    old_root = tmp_path / "old-root"
    locked.put("claude", app_secrets.APP_IDENTITY, "nostr.1", "moved-value", root=old_root)
    before = sorted(fake_keyring.targets())
    calls = len(fake_keyring.calls)
    old_id = app_secrets.root_id(old_root)
    assert app_secrets.get_at_root_id(old_id, "claude", app_secrets.APP_IDENTITY, "nostr.1") == "moved-value"
    assert app_secrets.get_at_root_id(app_secrets.root_id(root), "claude", app_secrets.APP_IDENTITY, "nostr.1") is None
    assert sorted(fake_keyring.targets()) == before
    assert not [c for c in fake_keyring.calls[calls:] if c[0] != "get"]
    assert not root.exists()                                                      # 지금 뿌리의 잠금 파일도 만들지 않는다
    for bad in ("", "nope", old_id.upper(), old_id + "0", None):
        with pytest.raises(ValueError):
            app_secrets.get_at_root_id(bad, "claude", app_secrets.APP_IDENTITY, "nostr.1")


# ── 색인은 같은 목록의 두 판 — 한 판이 쓰다 끊기거나 망가져도 다른 판이 실제를 덮는다 ─────────────────────

def _failing_sets(fake, matches):
    """가짜의 쓰기를 실패시킨다 — `matches(대상)` 가 참인 쓰기가 `PasswordSetError` 를 낸다. 돌려준 집합을 비우면 다시 된다."""
    from keyring.errors import PasswordSetError

    switch = {"on"}
    original = fake.set_password

    def set_password(service, username, password):
        if switch and matches(service):
            fake.calls.append(("set", service))
            raise PasswordSetError("the hermetic keyring refuses this write on purpose")
        return original(service, username, password)

    fake.set_password = set_password
    return switch


def _index_piece(root, target, piece):
    """`target` 이 어느 판이든 색인의 그 조각(`first-chunk` — 첫 조각, `head` — 머리)인가. 판을 집어 말하지 않는다 — 제자리에
    덮어쓰는 구현(예전의 하나뿐인 색인)에서도 같은 쓰기가 끊기게."""
    prefix = _index_prefix(root, "claude").lower()
    if not target.lower().startswith(prefix):
        return False
    rest = target.lower()[len(prefix):]   # "a" · "b" · "a:1" …
    return rest.endswith(":1") if piece == "first-chunk" else ":" not in rest


@pytest.mark.parametrize("piece", ["first-chunk", "head"])
def test_a_failed_index_write_keeps_the_last_committed_index(fake_keyring, root, piece):
    # 리뷰의 재현 — linear/bearer 를 둔 뒤 notion/bearer 의 색인 쓰기가 끊긴다. 예전에는 하나뿐인 색인을 덮어쓰다 깨져
    # 빈 색인으로 읽혔고, delete_agent 가 0 을 돌려주며 색인까지 지웠는데 Linear 비밀은 그대로 읽혔다.
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    assert _stored(fake_keyring, _index(root, "claude", "a"))   # 첫 판은 a 에 있다
    switch = _failing_sets(fake_keyring, lambda t: _index_piece(root, t, piece))
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "notion", "bearer", "notion-value", root=root)
    assert app_secrets.get("claude", "notion", "bearer", root=root) is None   # 색인이 먼저라 값은 쓰지 않았다
    assert app_secrets.apps("claude", root=root) == ["linear"]                # 마지막에 확정한 판이 그대로 읽힌다
    switch.clear()
    assert locked.delete_agent("claude", root=root) == 1
    assert app_secrets.get("claude", "linear", "bearer", root=root) is None
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]         # 끊긴 판의 조각까지 쓸려 나갔다


def test_a_retried_put_after_a_failed_index_write_covers_both_apps(fake_keyring, root):
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    switch = _failing_sets(fake_keyring, lambda t: t.startswith(_index_prefix(root, "claude")))
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "notion", "bearer", "notion-value", root=root)
    switch.clear()
    locked.put("claude", "notion", "bearer", "notion-value", root=root)   # 다시 하면 된다
    assert app_secrets.apps("claude", root=root) == ["linear", "notion"]
    assert locked.delete_agent("claude", root=root) == 2
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]


def _copy_of(root, target):
    """`target` 이 색인의 어느 판(`a` · `b`)의 항목인가 — 색인이 아니면 None."""
    prefix = _index_prefix(root, "claude").lower()
    return target.lower()[len(prefix):].split(":", 1)[0] if target.lower().startswith(prefix) else None


def _failing_copy(fake, root, which):
    """색인 쓰기가 `which` 번째로 손대는 판(0 — 먼저 쓰는 판, 1 — 나중 판)의 쓰기를 모두 실패시킨다. 판을 이름으로 집지 않는다.
    (스위치, 손댄 판의 차례) — 스위치를 비우면 다시 된다."""
    seen = []

    def matches(target):
        copy = _copy_of(root, target)
        if copy is None:
            return False
        if copy not in seen:
            seen.append(copy)
        return seen.index(copy) == which

    return _failing_sets(fake, matches), seen


def test_an_index_write_finishes_one_copy_before_the_other_and_the_value_comes_last(fake_keyring, root):
    locked.put("claude", "linear", "bearer", "v1", root=root)
    fake_keyring.calls.clear()
    locked.put("claude", "notion", "bearer", "v2", root=root)
    writes = [(op, target) for op, target in fake_keyring.calls if op in ("set", "delete")]
    copies = [_copy_of(root, target) for _op, target in writes]
    touched = [copy for copy in copies if copy is not None]
    assert sorted(set(touched)) == ["a", "b"]   # 두 판을 다 쓴다
    first = touched[0]
    assert touched == sorted(touched, key=lambda copy: copy != first)   # 먼저 쓰는 판을 끝낸 뒤에야 다른 판에 손댄다
    value_head = _head(root, "claude", "notion", "bearer").lower()
    first_value_write = min(i for i, (_op, target) in enumerate(writes) if target.lower().startswith(value_head))
    assert max(i for i, copy in enumerate(copies) if copy is not None) < first_value_write   # 값은 두 판을 다 쓴 뒤에
    both = {slot: json.loads(_stored(fake_keyring, _index(root, "claude", slot) + ":1")) for slot in ("a", "b")}
    assert both["a"] == both["b"] == {"v": 1, "seq": 2, "apps": {"linear": ["bearer"], "notion": ["bearer"]}}


@pytest.mark.parametrize("which", [0, 1], ids=["first-copy", "second-copy"])
def test_a_failed_write_of_either_index_copy_keeps_the_other_and_never_writes_the_value(fake_keyring, root, which):
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    switch, seen = _failing_copy(fake_keyring, root, which)
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "notion", "bearer", "notion-value", root=root)
    switch.clear()
    assert len(seen) == which + 1   # 먼저 쓰는 판에서 끊기면 나중 판은 손대지 않았다
    assert app_secrets.get("claude", "notion", "bearer", root=root) is None   # 값은 두 판을 다 쓴 뒤에야 쓴다
    # 남은 온전한 판이 실제를 덮는다 — 앞 판에서 끊기면 옛 목록, 뒤 판에서 끊기면 새 목록(값이 없는 notion 까지)이다.
    assert app_secrets.apps("claude", root=root) == (["linear"] if which == 0 else ["linear", "notion"])
    assert locked.delete_agent("claude", root=root) == 1
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]


# 바깥에서 한 판을 망가뜨리는 방법들 — 머리가 남는 셋(`HEADED_DAMAGE`)과 머리 · 판을 통째로 잃는 둘.
DAMAGE = {
    "first-chunk-lost": lambda fake, head: _drop(fake, head + ":1"),
    "chunk-edited": lambda fake, head: _plant(fake, head + ":1", "x" * len(_stored(fake, head + ":1"))),
    "head-garbled": lambda fake, head: _plant(fake, head, "not a head"),
    "head-lost": lambda fake, head: _drop(fake, head),
    "copy-lost": lambda fake, head: [_drop(fake, t) for t in fake.targets()
                                     if t.lower() == head.lower() or t.lower().startswith(head.lower() + ":")],
}
HEADED_DAMAGE = ("chunk-edited", "first-chunk-lost", "head-garbled")


@pytest.mark.parametrize("damage", sorted(DAMAGE))
@pytest.mark.parametrize("slot", ["a", "b"])
def test_one_damaged_index_copy_never_hides_an_app_from_delete_agent(fake_keyring, root, slot, damage):
    # 리뷰의 재현 — Linear 다음 Notion 을 두면 예전에는 한 판에 Linear 만, 새 판에 둘 다 있었다. 새 판의 첫 조각만 없애자 옛 판이
    # 채택돼 delete_agent 가 1 을 돌려주며 색인을 다 지웠는데 Notion 비밀은 그대로 읽혔다. 이제 두 판이 같은 목록의 사본이라 한 판이
    # 어떻게 망가져도 다른 판이 둘 다 적고 있다.
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    locked.put("claude", "notion", "bearer", "notion-value", root=root)
    DAMAGE[damage](fake_keyring, _index(root, "claude", slot))
    try:
        removed = locked.delete_agent("claude", root=root)
    except SecureStorageUnavailable:
        removed = None
    notion_readable = app_secrets.get("claude", "notion", "bearer", root=root) is not None
    assert removed is None or not notion_readable, "delete_agent reported success while the Notion secret was still readable"
    assert removed == 2 and not notion_readable   # 남은 판이 둘 다 적고 있어 끝까지 지운다
    assert app_secrets.get("claude", "linear", "bearer", root=root) is None
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]


@pytest.mark.parametrize("slot", ["a", "b"])
def test_a_failed_write_while_one_copy_is_damaged_leaves_the_intact_copy_alone(fake_keyring, root, slot):
    # 망가진 판을 먼저 쓴다(고른 판은 마지막) — 그 쓰기가 끊겨도 온전한 판은 손대지 않아 색인이 계속 읽힌다. 고른 판을 먼저 쓰면
    # 끊긴 순간 두 판이 다 망가져 이 에이전트의 비밀을 더는 쓰지도 지우지도 못한다.
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    DAMAGE["head-garbled"](fake_keyring, _index(root, "claude", slot))
    switch = _failing_sets(fake_keyring, lambda t: t.lower().startswith(_index_prefix(root, "claude").lower()))
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "notion", "bearer", "notion-value", root=root)
    switch.clear()
    assert app_secrets.apps("claude", root=root) == ["linear"]
    assert locked.delete_agent("claude", root=root) == 1
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]


def test_a_retried_put_rewrites_both_copies_before_its_value(fake_keyring, root):
    # 뒤 판의 쓰기가 첫 지우기에서 거절되면 뒤 판은 옛 목록 그대로 온전하고 앞 판만 새 목록이다. 다시 한 put 이 "이미 적혀 있다" 며
    # 색인을 건너뛰고 값을 쓰면 그 값은 한 판에만 적힌다 — 그 판이 망가지는 순간 delete_agent 가 옛 목록으로 끝났다고 한다.
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    seen, refusing = [], {"on"}

    def refuse_the_second_copy(target):
        copy = _copy_of(root, target)
        if copy is None:
            return False
        if copy not in seen:
            seen.append(copy)
        return bool(refusing) and seen.index(copy) == 1

    _macos_shaped(fake_keyring, denied=refuse_the_second_copy)
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "notion", "bearer", "notion-value", root=root)
    refusing.clear()
    assert app_secrets.apps("claude", root=root) == ["linear", "notion"]   # 차례 수가 큰 앞 판을 읽는다
    locked.put("claude", "notion", "bearer", "notion-value", root=root)
    DAMAGE["first-chunk-lost"](fake_keyring, _index(root, "claude", seen[0]))   # 새 목록을 먼저 적은 판을 망가뜨린다
    try:
        removed = locked.delete_agent("claude", root=root)
    except SecureStorageUnavailable:
        removed = None
    notion_readable = app_secrets.get("claude", "notion", "bearer", root=root) is not None
    assert removed is None or not notion_readable, "delete_agent reported success while the Notion secret was still readable"
    assert removed == 2 and not notion_readable
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]


@pytest.mark.parametrize("damage", HEADED_DAMAGE)
def test_damage_to_the_only_intact_copy_after_a_failed_index_write_fails_closed(fake_keyring, root, damage):
    # 뒤 판의 쓰기가 첫 조각에서 끊기면 뒤 판은 옛 머리에 조각이 빠진 채 남고 앞 판만 온전하다. 그 앞 판마저 바깥에서 망가지면
    # 읽히는 판이 없다 — 지울 목록을 모르니 지웠다고 하지 않는다.
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    switch, seen = _failing_copy(fake_keyring, root, 1)
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "notion", "bearer", "notion-value", root=root)
    switch.clear()
    DAMAGE[damage](fake_keyring, _index(root, "claude", seen[0]))
    for call in (lambda: locked.delete_agent("claude", root=root),
                 lambda: locked.delete_all("claude", "linear", root=root),
                 lambda: app_secrets.apps("claude", root=root)):
        with pytest.raises(SecureStorageUnavailable):
            call()
    assert app_secrets.get("claude", "linear", "bearer", root=root) == "linear-value"   # 아무것도 지우지 않았다


def test_index_copies_that_lost_every_head_still_list_what_they_held(fake_keyring, root):
    # 머리가 하나도 없어도 조각이 색인으로 읽히면 그 목록을 쓴다 — 예전에는 빈 색인으로 읽혀 delete_agent 가 0 을 돌려주는데 두 비밀이
    # 그대로 읽혔다.
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    locked.put("claude", "notion", "bearer", "notion-value", root=root)
    for slot in ("a", "b"):
        _drop(fake_keyring, _index(root, "claude", slot))
    assert app_secrets.apps("claude", root=root) == ["linear", "notion"]
    assert locked.delete_agent("claude", root=root) == 2
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]


def test_a_failed_index_write_then_a_lost_head_still_finds_every_stored_app(fake_keyring, root):
    # 앞 판의 머리 쓰기가 끊기면(앞 판은 머리 없이 새 목록) 뒤 판만 온전하다. 그 뒤 판의 머리마저 바깥에서 잃으면 머리가 하나도 없다 —
    # 머리 없이 남은 두 판의 목록을 합쳐 실제(linear)를 덮는다.
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    switch = _failing_sets(fake_keyring, lambda t: _index_piece(root, t, "head"))
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "notion", "bearer", "notion-value", root=root)
    switch.clear()
    headed = [slot for slot in ("a", "b") if _stored(fake_keyring, _index(root, "claude", slot)) is not None]
    assert len(headed) == 1
    _drop(fake_keyring, _index(root, "claude", headed[0]))
    assert app_secrets.apps("claude", root=root) == ["linear", "notion"]
    assert locked.delete_agent("claude", root=root) == 1
    assert app_secrets.get("claude", "linear", "bearer", root=root) is None
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]


def _failing_piece(fake, root, which, piece):
    """색인 쓰기가 `which` 번째로 손대는 판(0 — 먼저 쓰는 판, 1 — 나중 판)의 그 조각(`first-chunk` · `head`) 쓰기를 실패시킨다. 판을
    이름으로 집지 않는다. (스위치, 손댄 판의 차례) — 스위치를 비우면 다시 된다."""
    seen = []

    def matches(target):
        copy = _copy_of(root, target)
        if copy is None:
            return False
        if copy not in seen:
            seen.append(copy)
        return seen.index(copy) == which and _index_piece(root, target, piece)

    return _failing_sets(fake, matches), seen


@pytest.mark.parametrize("retry", ["recovered-first-chunk", "recovered-head", "damaged-first-chunk", "damaged-head"])
@pytest.mark.parametrize("damage", ["copy-lost", "head-lost"])
@pytest.mark.parametrize("which", [1, 0], ids=["second-copy", "first-copy"])
def test_a_retry_over_a_recovered_index_writes_the_damaged_copy_before_the_survivor(fake_keyring, root, which, damage, retry):
    # 리뷰의 재현([second-copy-copy-lost-recovered-first-chunk]) — Linear 를 둔 뒤 Notion 추가의 둘째 판(a) 머리 쓰기가 끊기면 a 는
    # 머리 없이 새 목록이고 b 만 온전하다. b 를 통째로 잃어도 apps() 는 a 로 둘 다 찾는다. 예전에는 머리 없이 읽은 목록의 자리를 버려
    # 다시 쓰기가 늘 a 부터 썼다 — a:1 쓰기가 끊기자 하나뿐인 판이 지워져 apps() 가 빈 목록이고 delete_agent 가 0 을 돌려주는데
    # Linear 비밀은 그대로 읽혔다. 이제 망가진 판을 먼저 끝까지 쓰고 목록을 증명하는 판을 마지막에 쓴다.
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    switch, seen = _failing_piece(fake_keyring, root, which, "head")
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "notion", "bearer", "notion-value", root=root)
    switch.clear()
    recovered = seen[which]
    damaged = "b" if recovered == "a" else "a"
    assert _stored(fake_keyring, _index(root, "claude", recovered)) is None   # 머리 없이 새 목록만 남았다
    DAMAGE[damage](fake_keyring, _index(root, "claude", damaged))
    assert app_secrets.apps("claude", root=root) == ["linear", "notion"]
    side, piece = retry.split("-", 1)
    target = recovered if side == "recovered" else damaged   # 이름으로 집는다 — 리뷰는 a:1 쓰기를 끊었다
    switch = _failing_sets(fake_keyring, lambda t: _copy_of(root, t) == target and _index_piece(root, t, piece))
    fake_keyring.calls.clear()
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "notion", "bearer", "notion-value", root=root)
    switch.clear()
    touched = [_copy_of(root, target) for op, target in fake_keyring.calls if op in ("set", "delete") and _copy_of(root, target)]
    assert app_secrets.apps("claude", root=root) == ["linear", "notion"]   # 목록을 증명하는 판이 남았다
    try:
        removed = locked.delete_agent("claude", root=root)
    except SecureStorageUnavailable:
        removed = None
    linear_readable = app_secrets.get("claude", "linear", "bearer", root=root) is not None
    assert removed is None or not linear_readable, "delete_agent reported success while the Linear secret was still readable"
    assert removed == 1 and not linear_readable
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]
    # 다시 쓰기는 망가진 판부터 — 남은 판은 다른 판을 끝까지 쓴 뒤에야 만진다(그 판에서 끊기면 아예 만지지 않는다).
    assert touched and touched[0] == damaged and touched == sorted(touched, key=lambda copy: copy != damaged)
    assert (recovered in touched) == (side == "recovered")


@pytest.mark.parametrize("piece", ["first-chunk", "head"])
def test_a_failed_rewrite_never_makes_a_headless_index_copy_vanish(fake_keyring, root, piece):
    # 이번 회차의 전수 탐침이 찾은 같은 부류(실패 → 실패 → 손상) — Notion 추가의 첫 판(b) 머리 쓰기가 끊기면 b 는 머리 없이 새 목록이다.
    # 예전에는 다시 한 put 이 b 의 첫 조각을 지운 뒤 쓰기가 끊기자 b 가 머리도 첫 조각도 없이 사라졌다("판이 없었다" 와 같다). 그 뒤
    # 온전한 a 를 바깥에서 잃으면 빈 색인으로 읽혀 delete_agent 가 0 을 돌려주는데 Linear 비밀은 그대로 읽혔다. 이제 머리 없는 판을
    # 다시 쓸 때는 머리를 먼저 써서, 끊긴 판은 머리가 남은 망가진 판이다 — 남은 판마저 잃으면 지웠다고 하지 않고 거절한다.
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    switch, seen = _failing_piece(fake_keyring, root, 0, "head")
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "notion", "bearer", "notion-value", root=root)
    switch.clear()
    first, other = seen[0], ("a" if seen[0] == "b" else "b")
    assert _stored(fake_keyring, _index(root, "claude", first)) is None   # 머리 없이 새 목록
    switch = _failing_sets(fake_keyring, lambda t: _copy_of(root, t) == first and _index_piece(root, t, piece))
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "notion", "bearer", "notion-value", root=root)
    switch.clear()
    traces = [t for t in fake_keyring.targets() if _copy_of(root, t) == first]
    assert traces, "the retried copy vanished: no head and no first chunk"
    DAMAGE["copy-lost"](fake_keyring, _index(root, "claude", other))   # 온전한 판을 바깥에서 잃는다
    try:
        removed = locked.delete_agent("claude", root=root)
    except SecureStorageUnavailable:
        removed = None
    linear_readable = app_secrets.get("claude", "linear", "bearer", root=root) is not None
    assert removed is None or not linear_readable, "delete_agent reported success while the Linear secret was still readable"
    if piece == "first-chunk":   # 머리를 먼저 썼으니 끊긴 판은 머리가 남은 망가진 판 — 읽을 판이 없어 거절이다
        assert removed is None and linear_readable
    else:                        # 머리 쓰기에서 끊겨 판은 그대로(머리 없이 새 목록) — 그 판으로 끝까지 지운다
        assert removed == 1 and not linear_readable


def test_a_readable_copy_is_used_even_when_the_other_copy_is_torn(fake_keyring, root):
    # 읽을 수 있는 판은 이 모듈이 끝까지 쓴 목록이라 실제를 덮는다(값은 두 판이 다 적은 뒤에야 쓴다). 다른 판이 머리가 남은 채 망가져
    # 있어도 그 판으로 읽고 끝까지 지운다. 예전처럼 온전한 판이 없는데 머리가 하나라도 있으면 거절하면, 머리 없는 판을 머리부터 다시
    # 쓰는 지금의 쓰기에서는 이 모듈 자신의 실패 셋만으로도(아래 시험) 이 에이전트의 비밀을 더는 지우지 못하게 된다.
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    locked.put("claude", "notion", "bearer", "notion-value", root=root)
    DAMAGE["head-garbled"](fake_keyring, _index(root, "claude", "a"))
    DAMAGE["head-lost"](fake_keyring, _index(root, "claude", "b"))
    assert app_secrets.apps("claude", root=root) == ["linear", "notion"]
    assert locked.delete_agent("claude", root=root) == 2
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]


def test_three_failed_index_writes_never_leave_the_agent_stuck(fake_keyring, root):
    # 실패만으로(바깥 손상 없이) 머리 없이 읽히는 판과 머리가 남은 망가진 판만 남을 수 있다 — 첫 put 의 a 머리 쓰기, delete_agent 가
    # 색인을 지우며 다시 쓰는 b 의 머리 쓰기, 다음 delete_agent 가 b 를 머리부터 다시 쓴 뒤의 첫 조각 쓰기가 차례로 끊길 때다. 그래도
    # 읽을 수 있는 a 로 읽고 끝까지 지운다.
    a, b = _index(root, "claude", "a"), _index(root, "claude", "b")
    for target, call in ((a, lambda: locked.put("claude", "linear", "bearer", "v", root=root)),
                         (b, lambda: locked.delete_agent("claude", root=root)),
                         (b + ":1", lambda: locked.delete_agent("claude", root=root))):
        switch = _failing_sets(fake_keyring, lambda t, target=target: t.lower() == target.lower())
        with pytest.raises(SecureStorageUnavailable):
            call()
        switch.clear()
    assert _stored(fake_keyring, a) is None and _stored(fake_keyring, a + ":1")   # a: 머리 없이 읽히는 판
    assert _stored(fake_keyring, b) and _stored(fake_keyring, b + ":1") is None   # b: 머리가 남은 망가진 판
    assert app_secrets.apps("claude", root=root) == ["linear"]   # 값은 없다(색인이 실제를 덮는다)
    assert locked.delete_agent("claude", root=root) == 0
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]


@pytest.mark.parametrize("case", ["head-refused-then-first-chunk-lost", "first-chunk-refused-then-head-lost", "three-damages"])
def test_a_copy_left_with_only_a_later_chunk_is_still_a_trace(fake_keyring, root, case):
    # 독립 검토의 재현 — 두 조각짜리 색인에서 put(ccc) 의 먼저 쓰는 판(b) 머리(또는 첫 조각) 쓰기가 끊긴 뒤, 그 판의 첫 조각(또는
    # 머리)과 다른 판을 통째로 잃으면 b 에는 둘째 조각만 남는다(실패 없이 손상 셋으로도). 예전에는 1 부터 이어진 조각만 보아 그 판을
    # "흔적 없음" 으로 읽었다 — apps() 가 빈 목록, delete_agent 가 0 인데 비밀 열여덟이 읽혔고, 이어진 put 이 남은 조각마저 지웠다.
    # 이제 조각이 하나라도 남은 판은 흔적이라, 읽을 판이 없으면 지웠다고 하지 않고 새 색인으로 덮지도 않는다.
    _two_chunk_index(root)
    if case == "three-damages":
        first = "b"
        DAMAGE["head-lost"](fake_keyring, _index(root, "claude", first))
        DAMAGE["first-chunk-lost"](fake_keyring, _index(root, "claude", first))
    else:
        piece, damage = ("head", "first-chunk-lost") if case.startswith("head") else ("first-chunk", "head-lost")
        switch, seen = _failing_piece(fake_keyring, root, 0, piece)
        with pytest.raises(SecureStorageUnavailable):
            locked.put("claude", "ccc", "bearer", "ccc-value", root=root)
        switch.clear()
        first = seen[0]
        DAMAGE[damage](fake_keyring, _index(root, "claude", first))
    DAMAGE["copy-lost"](fake_keyring, _index(root, "claude", "a" if first == "b" else "b"))
    left = [t for t in fake_keyring.targets() if _copy_of(root, t)]
    assert left == [_index(root, "claude", first) + ":2"]   # 머리도 첫 조각도 없이 둘째 조각만 남았다
    before = dict(fake_keyring.entries)
    for call in (lambda: app_secrets.apps("claude", root=root),
                 lambda: locked.delete_agent("claude", root=root),
                 lambda: locked.put("claude", "ddd", "bearer", "ddd-value", root=root)):
        with pytest.raises(SecureStorageUnavailable) as caught:
            call()
        assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert fake_keyring.entries == before   # 아무것도 쓰거나 지우지 않았다 — 남은 흔적도 그대로다
    readable = [f for app in ("aaa", "bbb") for f in LONG_FIELDS if app_secrets.get("claude", app, f, root=root) is not None]
    assert len(readable) == 18   # 지웠다고 하지 않았으니 비밀은 그대로다


def test_two_headless_copies_that_do_not_cover_each_other_are_never_rewritten(fake_keyring, root):
    # 머리 없이 남은 두 판이 서로 다른 앱을 적었다 — 이 모듈의 쓰기 · 지우기는 이렇게 남기지 않는다(두 판은 늘 한 번의 쓰기만큼
    # 다르다). 어느 판을 먼저 덮어써도 끊기는 순간 그 판에만 적힌 앱을 잃으므로, 색인을 늘리거나 줄이는 쓰기는 키링을 만지기 전에
    # 값 없이 거절한다. 읽기는 합친 목록이고, delete_agent 는 두 판에 적힌 값을 다 지운 뒤에야 색인을 지운다.
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    locked.put("claude", "notion", "bearer", "notion-value", root=root)
    a, b = _index(root, "claude", "a"), _index(root, "claude", "b")
    for head in (a, b):
        DAMAGE["copy-lost"](fake_keyring, head)
    _plant(fake_keyring, a + ":1", app_secrets._index_text(5, {"linear": ["bearer"]}))
    _plant(fake_keyring, b + ":1", app_secrets._index_text(5, {"notion": ["bearer"]}))
    assert app_secrets.apps("claude", root=root) == ["linear", "notion"]
    before = dict(fake_keyring.entries)
    for call in (lambda: locked.put("claude", "github", "bearer", "v", root=root),
                 lambda: locked.put("claude", "linear", "bearer", "linear-value-2", root=root),
                 lambda: locked.delete("claude", "github", "bearer", root=root)):
        with pytest.raises(SecureStorageUnavailable) as caught:
            call()
        assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert fake_keyring.entries == before   # 색인도 값도 그대로다
    assert locked.delete_agent("claude", root=root) == 2
    assert app_secrets.get("claude", "linear", "bearer", root=root) is None
    assert app_secrets.get("claude", "notion", "bearer", root=root) is None
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]


def test_a_failed_index_shrink_keeps_a_superset_and_the_next_delete_finishes(fake_keyring, root):
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    locked.put("claude", "notion", "bearer", "notion-value", root=root)
    switch = _failing_sets(fake_keyring, lambda t: t.startswith(_index_prefix(root, "claude")))
    with pytest.raises(SecureStorageUnavailable):
        locked.delete_all("claude", "notion", root=root)   # 값은 지웠고 색인 줄이기에서 끊겼다 — 끝났다고 하지 않는다
    switch.clear()
    assert app_secrets.get("claude", "notion", "bearer", root=root) is None
    assert app_secrets.apps("claude", root=root) == ["linear", "notion"]   # 색인은 실제를 덮는다
    assert locked.delete_agent("claude", root=root) == 1
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]


@pytest.mark.parametrize("damage", HEADED_DAMAGE)
def test_an_index_that_cannot_be_read_is_never_reported_as_deleted(fake_keyring, root, damage):
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    locked.put("claude", "notion", "bearer", "notion-value", root=root)
    for slot in ("a", "b"):   # 두 판을 다 바깥에서 망가뜨린다(머리는 남는다) — 이 모듈의 쓰기는 이런 상태를 남기지 않는다
        DAMAGE[damage](fake_keyring, _index(root, "claude", slot))
    for call in (lambda: locked.delete_agent("claude", root=root),
                 lambda: locked.delete_all("claude", "linear", root=root),
                 lambda: app_secrets.apps("claude", root=root),
                 lambda: app_secrets.fields("claude", "linear", root=root),
                 lambda: locked.put("claude", "github", "bearer", "v", root=root)):   # 남은 앱을 잊은 새 색인으로 덮지 않는다
        with pytest.raises(SecureStorageUnavailable) as caught:
            call()
        assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert app_secrets.get("claude", "linear", "bearer", root=root) == "linear-value"   # 아무것도 지우지 않았다
    assert app_secrets.get("claude", "notion", "bearer", root=root) == "notion-value"
    assert app_secrets.get("claude", "github", "bearer", root=root) is None


def test_headless_leftovers_of_a_failed_first_index_write_list_a_superset(fake_keyring, root):
    # 첫 판의 쓰기가 머리 전에 끊긴 조각 — 머리가 하나도 없으니 그 조각이 색인으로 읽히면 그 목록을 쓴다. 값은 두 판을 다 쓴 뒤에야
    # 쓰므로 linear 의 값은 없다(목록이 실제를 덮는다). 다음 지우기가 조각까지 쓸어 낸다.
    switch = _failing_sets(fake_keyring, lambda t: t.lower() == _index(root, "claude", "a").lower())
    with pytest.raises(SecureStorageUnavailable):
        locked.put("claude", "linear", "bearer", "v", root=root)
    switch.clear()
    assert [t for t in fake_keyring.targets() if ":claude:" in t] == [_index(root, "claude", "a") + ":1"]
    assert app_secrets.get("claude", "linear", "bearer", root=root) is None
    assert app_secrets.apps("claude", root=root) == ["linear"]
    assert locked.delete_agent("claude", root=root) == 0
    assert fake_keyring.targets() == []


def test_headless_leftovers_that_do_not_read_as_an_index_fail_closed(fake_keyring, root):
    # 머리가 하나도 없는데 색인으로 읽히지 않는 조각(덜 남은 조각)이 남았다 — 그 판이 마지막 목록이었는지 증명할 수 없으니 값 없이
    # 거절한다. 이 모듈의 쓰기 · 지우기가 끊겨서는 이런 판만 남지 않는다(머리 전에 옛 조각을 지우고, 색인은 빈 목록으로 다시 쓴 뒤
    # 지운다 — 아래 두 시험).
    _plant(fake_keyring, _index(root, "claude", "a") + ":1", '{"v":1,"seq":3,"apps":{"lin')
    before = fake_keyring.targets()
    for call in (lambda: app_secrets.apps("claude", root=root),
                 lambda: locked.delete_agent("claude", root=root),
                 lambda: locked.delete_all("claude", "linear", root=root),
                 lambda: locked.put("claude", "linear", "bearer", "v", root=root)):
        with pytest.raises(SecureStorageUnavailable) as caught:
            call()
        assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert fake_keyring.targets() == before   # 아무것도 쓰거나 지우지 않았다


# 이름이 긴 Custom 칸 아홉 — 앱 둘이면 색인 글이 두 조각, 하나면 한 조각이다.
LONG_FIELDS = [app_secrets.env_field("VAR_" + "X" * 50 + f"{i:02d}") for i in range(9)]


def _two_chunk_index(root):
    for app in ("aaa", "bbb"):
        for field in LONG_FIELDS:
            locked.put("claude", app, field, f"{app}-{field[-2:]}", root=root)


@pytest.mark.parametrize("op", ["delete_agent", "delete_all"])
@pytest.mark.parametrize("which", [0, 1], ids=["first-copy", "second-copy"])
def test_a_failed_shrink_then_a_lost_copy_never_reports_done(fake_keyring, root, which, op):
    # 독립 검토의 재현 — 두 조각짜리 색인이 한 조각으로 줄어드는 쓰기에서 한 판의 머리 쓰기가 끊기면, 예전에는 그 판에 머리 없이 새
    # 첫 조각과 옛 둘째 조각이 남아 색인으로 읽히지 않았다. 그 뒤 다른 판이 통째로 없어지면 빈 색인으로 읽혀, delete_agent ·
    # delete_all 이 0 을 돌려주는데 bbb 비밀 아홉이 그대로 읽혔다.
    _two_chunk_index(root)
    assert all(json.loads(_stored(fake_keyring, _index(root, "claude", slot)))["n"] == 2 for slot in ("a", "b"))
    seen = []

    def head_of_that_copy(target):
        copy = _copy_of(root, target)
        if copy is None:
            return False
        if copy not in seen:
            seen.append(copy)
        return seen.index(copy) == which and _index_piece(root, target, "head")

    switch = _failing_sets(fake_keyring, head_of_that_copy)
    with pytest.raises(SecureStorageUnavailable):
        locked.delete_all("claude", "aaa", root=root)   # aaa 의 값은 지웠고, 색인 줄이기의 머리 쓰기에서 끊겼다
    switch.clear()
    DAMAGE["copy-lost"](fake_keyring, _index(root, "claude", "b" if seen[which] == "a" else "a"))
    try:
        removed = (locked.delete_agent("claude", root=root) if op == "delete_agent"
                   else locked.delete_all("claude", "bbb", root=root))
    except SecureStorageUnavailable:
        removed = None
    readable = [field for field in LONG_FIELDS if app_secrets.get("claude", "bbb", field, root=root) is not None]
    assert removed is None or not readable, f"{op} returned {removed} while {len(readable)} bbb secrets were readable"
    assert removed == 9 and not readable   # 머리를 잃은 판이 새 목록을 그대로 들고 있다


def test_a_failed_head_write_leaves_only_the_new_chunks(fake_keyring, root):
    # 옛 조각은 머리를 쓰기 전에 지운다 — 머리 쓰기가 끊긴 판에는 새 목록의 조각만 남아 그대로 읽힌다.
    _two_chunk_index(root)
    switch = _failing_sets(fake_keyring, lambda t: _index_piece(root, t, "head"))
    with pytest.raises(SecureStorageUnavailable):
        locked.delete_all("claude", "aaa", root=root)
    switch.clear()
    headless = [slot for slot in ("a", "b") if _stored(fake_keyring, _index(root, "claude", slot)) is None]
    assert len(headless) == 1
    head = _index(root, "claude", headless[0])
    assert [t for t in fake_keyring.targets() if t.lower().startswith(head.lower())] == [head + ":1"]
    assert json.loads(_stored(fake_keyring, head + ":1"))["apps"] == {"bbb": sorted(LONG_FIELDS)}


def test_a_headless_copy_with_an_old_tail_still_reads_its_list(fake_keyring, root):
    # 머리 없는 판 뒤에 옛 조각이 붙어 있어도 앞부분이 색인으로 읽히면 그 목록을 쓴다(이 모듈의 쓰기는 이제 그렇게 남기지 않지만,
    # 남아 있으면 지울 목록을 잃지 않게).
    locked.put("claude", "linear", "bearer", "linear-value", root=root)
    a, b = _index(root, "claude", "a"), _index(root, "claude", "b")
    DAMAGE["copy-lost"](fake_keyring, b)
    _drop(fake_keyring, a)                      # a 는 머리를 잃었고
    _plant(fake_keyring, a + ":2", "x" * 200)   # 뒤에 옛 조각이 붙어 있다
    assert app_secrets.apps("claude", root=root) == ["linear"]
    assert locked.delete_agent("claude", root=root) == 1
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]


def test_a_failed_index_erase_never_leaves_the_agent_stuck(fake_keyring, root):
    # 여러 조각짜리 판을 바로 지우다 뒤 판에서 끊기면 머리 없이 앞 조각만 남는다 — 그런 판은 거절이라 이 에이전트의 비밀을 더는 쓰지도
    # 지우지도 못한다. 색인을 지울 때는 두 판을 한 조각짜리 빈 목록으로 다시 쓴 뒤 지우므로, 어디서 끊겨도 빈 색인으로 읽힌다.
    _two_chunk_index(root)
    allowed, refusing = [], {"on"}

    def refuse_the_second_erase(target):
        copy = _copy_of(root, target)
        if copy is None or not target.lower().endswith(":1"):
            return False
        if _stored(fake_keyring, _index(root, "claude", copy)) is not None:
            return False   # 머리가 있으면 다시 쓰는 중이다(지우는 중이 아니다)
        if not allowed:
            allowed.append(copy)
            return False
        return bool(refusing) and copy != allowed[0]

    _macos_shaped(fake_keyring, denied=refuse_the_second_erase)
    with pytest.raises(SecureStorageUnavailable):
        locked.delete_agent("claude", root=root)   # 값은 다 지웠고, 뒤 판의 첫 조각 지우기가 거절됐다
    refusing.clear()
    assert all(app_secrets.get("claude", app, field, root=root) is None for app in ("aaa", "bbb") for field in LONG_FIELDS)
    assert app_secrets.apps("claude", root=root) == []   # 읽힌다 — 남은 것은 빈 목록이다
    assert locked.delete_agent("claude", root=root) == 0
    assert not [t for t in fake_keyring.targets() if ":claude:" in t]
    locked.put("claude", "linear", "bearer", "v", root=root)   # 다시 쓸 수 있다
    assert app_secrets.apps("claude", root=root) == ["linear"]


# ── 지우기 — 정말 없을 때만 멱등이다(macOS Keychain 의 꼴) ─────────────────────────────

def _macos_shaped(fake, denied):
    """keyring 25.7 의 macOS 백엔드 꼴로 가짜의 지우기를 바꾼다 — 읽기는 그대로 되고, 지우기는 무엇이 잘못되든 `PasswordDeleteError`
    로 감싸 낸다(항목이 없을 때도, Keychain 이 거절할 때도 — 원래 오류는 `__cause__`). `denied(대상)` 가 참인 항목은 거절해 남긴다."""
    from keyring.errors import PasswordDeleteError

    def keychain_error(name, status, text):
        return type(name, (Exception,), {"__module__": "keyring.backends.macOS.api"})(status, text)

    original = fake.delete_password

    def delete_password(service, username):
        if fake._read(service) is None:
            fake.calls.append(("delete", service))
            cause = keychain_error("NotFound", -25300, "Item not found")
        elif denied(service):
            fake.calls.append(("delete", service))
            cause = keychain_error("KeychainDenied", -128, "Keychain Access Denied")
        else:
            return original(service, username)
        raise PasswordDeleteError(f"Can't delete password in keychain: {cause}") from cause

    fake.delete_password = delete_password


def test_a_keychain_that_refuses_to_delete_is_never_reported_as_deleted(fake_keyring, root):
    locked.put("claude", "linear", "bearer", "keep-linear", root=root)
    locked.put("claude", "notion", "oauth_tokens", "keep-notion-" + "n" * 1500, root=root)
    _macos_shaped(fake_keyring, denied=lambda target: True)   # 리뷰의 가짜 — 읽기는 되고 지우기만 그 예외로 거절한다
    for call in (lambda: locked.delete_all("claude", "linear", root=root),
                 lambda: locked.delete_agent("claude", root=root),
                 lambda: locked.delete("claude", "notion", "oauth_tokens", root=root)):
        with pytest.raises(SecureStorageUnavailable) as caught:
            call()
        assert str(caught.value) == app_secrets.UNAVAILABLE_MESSAGE
        assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert app_secrets.get("claude", "linear", "bearer", root=root) == "keep-linear"
    assert app_secrets.get("claude", "notion", "oauth_tokens", root=root) == "keep-notion-" + "n" * 1500
    assert app_secrets.apps("claude", root=root) == ["linear", "notion"]   # 색인도 남아 다음에 다시 지울 수 있다


def test_a_keychain_that_refuses_only_the_index_still_does_not_report_done(fake_keyring, root):
    locked.put("claude", "linear", "bearer", "v", root=root)
    refused = {"index"}
    _macos_shaped(fake_keyring, denied=lambda target: "index" in refused and ":_index" in target)
    with pytest.raises(SecureStorageUnavailable):
        locked.delete_all("claude", "linear", root=root)
    assert app_secrets.get("claude", "linear", "bearer", root=root) is None   # 값은 지웠다
    assert app_secrets.apps("claude", root=root) == ["linear"]                # 색인은 실제를 덮은 채 남았다
    refused.clear()
    assert locked.delete_agent("claude", root=root) == 0
    assert fake_keyring.targets() == []


def test_a_keychain_that_reports_a_missing_item_stays_idempotent(fake_keyring, root):
    _macos_shaped(fake_keyring, denied=lambda target: False)
    locked.put("claude", "linear", "bearer", "v" * 1500, root=root)   # 새 대상마다 먼저 지운다 — 없다는 답을 받아 넘어간다
    assert app_secrets.get("claude", "linear", "bearer", root=root) == "v" * 1500
    assert locked.delete_all("claude", "linear", root=root) == 1
    assert locked.delete_all("claude", "linear", root=root) == 0
    assert locked.delete("claude", "linear", "bearer", root=root) is False
    assert locked.delete_agent("claude", root=root) == 0
    assert fake_keyring.targets() == []


def test_a_delete_whose_read_back_also_fails_is_unavailable(fake_keyring, root):
    locked.put("claude", "linear", "bearer", "v", root=root)
    _macos_shaped(fake_keyring, denied=lambda target: True)
    original_get = fake_keyring.get_password
    failing = {"on": False}

    def get_password(service, username):
        if failing["on"]:
            from keyring.errors import KeyringLocked
            raise KeyringLocked("Can't get password from keychain")
        return original_get(service, username)

    fake_keyring.get_password = get_password
    with app_secrets.lock("claude", root=root):
        kr = app_secrets._load_backend()
        failing["on"] = True
        with pytest.raises(SecureStorageUnavailable) as caught:
            app_secrets._raw_delete(kr, _head(root, "claude", "linear", "bearer"))
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    failing["on"] = False
    assert app_secrets.get("claude", "linear", "bearer", root=root) == "v"


# ── 뿌리 ─────────────────────────────────────────────────────────────────

def test_two_roots_never_read_each_other(fake_keyring, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    locked.put("claude", "linear", "bearer", "value-a", root=a)
    assert app_secrets.get("claude", "linear", "bearer", root=b) is None
    assert app_secrets.has("claude", "linear", "bearer", root=b) is False
    locked.put("claude", "linear", "bearer", "value-b", root=b)
    assert app_secrets.get("claude", "linear", "bearer", root=a) == "value-a"
    assert app_secrets.get("claude", "linear", "bearer", root=b) == "value-b"
    assert locked.delete_agent("claude", root=a) == 1
    assert app_secrets.get("claude", "linear", "bearer", root=b) == "value-b"


def test_the_default_root_is_storage_root(fake_keyring, monkeypatch, tmp_path):
    from backend import storage

    hub = tmp_path / "hub"
    monkeypatch.setattr(storage, "root", lambda: hub)
    assert app_secrets.root_path() == hub
    assert app_secrets.root_id() == app_secrets.root_id(hub)
    locked.put("claude", "linear", "bearer", "default-root-value")
    assert app_secrets.get("claude", "linear", "bearer", root=hub) == "default-root-value"
    assert (app_secrets.locks_dir(hub) / "secrets-claude.lock").is_file()


def test_root_id_is_sixteen_hex_and_stable_across_spellings(tmp_path):
    base = tmp_path / "Data"
    (base / "x").mkdir(parents=True)
    rid = app_secrets.root_id(base)
    assert re.fullmatch(r"[0-9a-f]{16}", rid)
    assert app_secrets.root_id(str(base)) == rid
    assert app_secrets.root_id(str(base) + os.sep) == rid
    assert app_secrets.root_id(base / "x" / "..") == rid
    if os.name == "nt":
        assert app_secrets.root_id(str(base).upper()) == rid
        assert app_secrets.root_id(str(base).lower()) == rid
    assert app_secrets.root_id(tmp_path / "Other") != rid


def test_the_lock_file_sits_under_locks_dir(fake_keyring, root):
    assert app_secrets.locks_dir(root) == root / "config" / "apps" / "locks"
    locked.put("claude", "linear", "bearer", "v", root=root)
    locked.put(APP_CLIENT, "slack", "oauth_client", "c", root=root)
    assert (app_secrets.locks_dir(root) / "secrets-claude.lock").is_file()
    assert (app_secrets.locks_dir(root) / "secrets-_client.lock").is_file()


def test_an_unavailable_keyring_touches_no_lock_file_on_reads(monkeypatch, root):
    def unavailable():
        raise SecureStorageUnavailable()

    monkeypatch.setattr(app_secrets, "_load_backend", unavailable)
    for read in (lambda: app_secrets.get("claude", "linear", "bearer", root=root),
                 lambda: app_secrets.has("claude", "linear", "bearer", root=root),
                 lambda: app_secrets.fields("claude", "linear", root=root),
                 lambda: app_secrets.apps("claude", root=root)):
        with pytest.raises(SecureStorageUnavailable):
            read()
    assert not root.exists()
    # 잠금은 키링을 고르지 않는다 — 키링을 쓸 수 없어도 끊기가 그 안에서 기록의 세대를 올린다. 쓰기는 잠금 안에서 거절된다.
    with app_secrets.lock("claude", root=root):
        with pytest.raises(SecureStorageUnavailable):
            app_secrets.put("claude", "linear", "bearer", "v", root=root)
    assert (app_secrets.locks_dir(root) / "secrets-claude.lock").is_file()


# ── 잠금 — 쓰기 · 지우기는 그 에이전트의 잠금 안에서만(PRD §6.2 · §7) ─────────────────────

WRITES = {
    "put": lambda r: app_secrets.put("claude", "linear", "bearer", "v", root=r),
    "delete": lambda r: app_secrets.delete("claude", "linear", "bearer", root=r),
    "delete_all": lambda r: app_secrets.delete_all("claude", "linear", root=r),
    "delete_agent": lambda r: app_secrets.delete_agent("claude", root=r),
}


@pytest.mark.parametrize("name", sorted(WRITES))
def test_a_write_outside_the_lock_is_refused_before_the_keyring(fake_keyring, root, name):
    locked.put("claude", "linear", "bearer", "kept", root=root)
    fake_keyring.calls.clear()
    with pytest.raises(LockNotHeld) as caught:
        WRITES[name](root)
    assert str(caught.value) == app_secrets.LOCK_MESSAGE
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert fake_keyring.calls == []
    assert app_secrets.get("claude", "linear", "bearer", root=root) == "kept"


def test_another_agents_or_roots_lock_does_not_allow_a_write(fake_keyring, root, tmp_path):
    with app_secrets.lock("codex", root=root):
        assert app_secrets.held("codex", root=root) and not app_secrets.held("claude", root=root)
        with pytest.raises(LockNotHeld):
            app_secrets.put("claude", "linear", "bearer", "v", root=root)
    with app_secrets.lock("claude", root=tmp_path / "other-root"):
        with pytest.raises(LockNotHeld):
            app_secrets.put("claude", "linear", "bearer", "v", root=root)
    assert fake_keyring.targets() == []


def test_the_lock_is_reentrant_in_one_thread(fake_keyring, root):
    assert not app_secrets.held("claude", root=root)
    with app_secrets.lock("claude", root=root):
        with app_secrets.lock("claude", root=str(root)):   # 같은 폴더의 다른 철자도 같은 잠금
            app_secrets.put("claude", "linear", "bearer", "v1", root=root)
            assert app_secrets.get("claude", "linear", "bearer", root=root) == "v1"   # 읽기도 다시 들어간다
        assert app_secrets.held("claude", root=root)   # 안쪽이 끝나도 바깥이 쥐고 있다
        app_secrets.put("claude", "linear", "bearer", "v2", root=root)
        assert app_secrets.fields("claude", "linear", root=root) == ["bearer"]
        assert app_secrets.apps("claude", root=root) == ["linear"]
        assert app_secrets.delete_all("claude", "linear", root=root) == 1
    assert not app_secrets.held("claude", root=root)
    with pytest.raises(LockNotHeld):
        app_secrets.put("claude", "linear", "bearer", "v3", root=root)


def test_the_lock_is_released_when_the_body_raises(fake_keyring, root):
    with pytest.raises(RuntimeError):
        with app_secrets.lock("claude", root=root):
            with app_secrets.lock("claude", root=root):
                raise RuntimeError("boom")
    assert not app_secrets.held("claude", root=root)
    with app_secrets.lock("claude", root=root, timeout=1):   # 파일 잠금도 풀렸다
        pass


def test_the_lock_excludes_other_threads(fake_keyring, root):
    entered, release = threading.Event(), threading.Event()

    def holder():
        with app_secrets.lock("claude", root=root):
            entered.set()
            release.wait(30)

    thread = threading.Thread(target=holder)
    thread.start()
    try:
        assert entered.wait(30)
        assert not app_secrets.held("claude", root=root)   # 다른 스레드가 쥔 잠금은 이 스레드의 것이 아니다
        with pytest.raises(LockNotHeld):
            app_secrets.put("claude", "linear", "bearer", "v", root=root)
        with pytest.raises(TimeoutError):
            with app_secrets.lock("claude", root=root, timeout=0.3):
                pass
    finally:
        release.set()
        thread.join(30)
    assert fake_keyring.targets() == []
    with app_secrets.lock("claude", root=root, timeout=5):
        app_secrets.put("claude", "linear", "bearer", "v", root=root)
    assert app_secrets.get("claude", "linear", "bearer", root=root) == "v"


def test_a_raw_holder_of_the_lock_file_blocks_reads_and_the_lock(fake_keyring, root, monkeypatch):
    # 이 모듈을 거치지 않고 같은 잠금 파일을 쥔 쪽(다른 프로세스와 같은 꼴)도 막는다 — 기다리다 TimeoutError, 키링은 그대로.
    locked.put("claude", "linear", "bearer", "v", root=root)
    monkeypatch.setattr(filelock, "_TIMEOUT_SEC", 0.2)
    with filelock.exclusive(app_secrets.locks_dir(root) / "secrets-claude.lock"):
        with pytest.raises(TimeoutError):
            app_secrets.get("claude", "linear", "bearer", root=root)
        with pytest.raises(TimeoutError):
            with app_secrets.lock("claude", root=root):
                pass
    assert app_secrets.get("claude", "linear", "bearer", root=root) == "v"


def test_another_asyncio_task_does_not_reenter_the_lock(fake_keyring, root):
    # 한 스레드의 두 과제 — 잠금을 쥔 과제가 await 하는 사이 다른 과제가 그 잠금에 다시 들어가 쓰지 못한다.
    async def main():
        inside, done = asyncio.Event(), asyncio.Event()
        outcome = {}

        async def owner():
            with app_secrets.lock("claude", root=root):
                outcome["owner_held"] = app_secrets.held("claude", root=root)
                inside.set()
                await done.wait()

        async def other():
            await inside.wait()
            outcome["other_held"] = app_secrets.held("claude", root=root)
            try:
                app_secrets.put("claude", "linear", "bearer", "v", root=root)
            except LockNotHeld:
                outcome["other_refused"] = True
            done.set()

        await asyncio.gather(owner(), other())
        return outcome

    assert asyncio.run(main()) == {"owner_held": True, "other_held": False, "other_refused": True}
    assert fake_keyring.targets() == []


def test_another_process_id_does_not_reenter_the_lock(fake_keyring, root, monkeypatch):
    # fork 한 자식은 부모의 스레드 id 를 그대로 물려받는다 — 쥔 쪽이 프로세스까지 가르지 않으면 자식이 부모의 잠금에 다시 들어간다.
    # 프로세스 id 만 바꿔 그 자식의 자리에 선다(Windows 에는 fork 가 없다 — 실제 fork 는 아래 POSIX 시험이 잰다).
    real_pid = os.getpid()
    with app_secrets.lock("claude", root=root):
        with monkeypatch.context() as patched:
            patched.setattr(os, "getpid", lambda: real_pid + 1)
            assert not app_secrets.held("claude", root=root)
            with pytest.raises(LockNotHeld):
                app_secrets.put("claude", "linear", "bearer", "v", root=root)
            with pytest.raises(TimeoutError):   # 다시 들어가지 않고 파일 잠금에서 기다린다
                with app_secrets.lock("claude", root=root, timeout=0.3):
                    pass
        assert app_secrets.held("claude", root=root)   # 제 프로세스로 돌아오면 그대로 쥐고 있다
    assert fake_keyring.targets() == []


def test_a_release_in_another_process_leaves_the_os_lock_alone(fake_keyring, root, monkeypatch):
    # 리뷰의 재현의 뿌리 — fork 한 자식이 물려받은 잠금 파일 번호를 떼어 내지 못한 채(/dev/null 을 못 열었거나 dup2 가 실패해) 부모의
    # with 블록을 빠져나가면, 그 번호는 부모와 같은 열린 파일 설명자라 놓는 순간(`LOCK_UN`) 부모가 아직 쥔 잠금이 풀렸다. 이제 놓기 ·
    # 닫기는 그 파일을 연 프로세스에서만 돈다(놓는 그때 잰다). 프로세스 id 만 바꿔 그 자식의 자리에 선다 — Windows 에도 돈다.
    real_pid = os.getpid()
    block = app_secrets.lock("claude", root=root)
    block.__enter__()
    opened = set(app_secrets._held_fds)
    with monkeypatch.context() as patched:
        patched.setattr(os, "getpid", lambda: real_pid + 1)
        block.__exit__(None, None, None)   # "자식" 이 부모의 with 블록을 빠져나간다
    try:
        assert opened and app_secrets._held_fds == opened   # 연 프로세스가 아니면 번호를 지우지도 닫지도 않는다
        assert _another_process_takes_the_lock(root, 0.5) == "waited"   # 부모의 잠금은 그대로다
    finally:
        for fd in opened & app_secrets._held_fds:   # 자식 자리에서 남겨 둔 번호를 연 프로세스로서 놓고 닫는다
            try:
                with open(fd, "ab", buffering=0, closefd=False) as handle:
                    filelock._release(handle)
            except OSError:
                pass   # 이미 풀렸다(놓기를 가르지 못한 판) — 그래도 번호는 거둔다(다음 시험에 새지 않게)
            app_secrets._held_fds.discard(fd)
            os.close(fd)
    assert _another_process_takes_the_lock(root, 10) == "entered"
    assert fake_keyring.targets() == []


def test_the_fork_hook_closes_inherited_lock_file_numbers_without_taking_new_ones(monkeypatch, caplog, tmp_path):
    # 자식의 at-fork 훅은 새 번호를 받지 않는다 — 예전에는 /dev/null 을 열어 덮어쓰려다, 번호가 모자라면(EMFILE) 거기서 끊겨 물려받은
    # 번호가 부모의 잠금을 그대로 쥐었다. 이제 물려받은 번호를 닫기만 하고, 닫지 못한 것은(이미 닫혀 있던 것은 빼고) 값 · 번호 없이
    # 경고한다. 훅을 직접 부른다 — Windows 에도 돈다(실제 fork 는 아래 POSIX 시험이 잰다).
    kept = os.open(tmp_path / "kept.lock", os.O_WRONLY | os.O_CREAT)
    stubborn = os.open(tmp_path / "stubborn.lock", os.O_WRONLY | os.O_CREAT)
    gone = os.open(tmp_path / "gone.lock", os.O_WRONLY | os.O_CREAT)
    os.close(gone)
    real_close = os.close
    for name, value in (("_held_fds", {kept, stubborn, gone}), ("_held", {"inherited": 1}),
                        ("_held_guard", app_secrets._held_guard)):   # 훅이 바꿔 둔 셋을 시험 뒤에 되돌린다
        monkeypatch.setattr(app_secrets, name, value)

    def close(fd):
        if fd == stubborn:
            raise OSError(errno.EIO, "synthetic close failure")
        return real_close(fd)

    def no_new_number(*args, **kwargs):
        raise AssertionError("the fork hook took a new file number")

    try:
        with monkeypatch.context() as patched, caplog.at_level(logging.WARNING, logger="nabla.app_secrets"):
            patched.setattr(os, "close", close)
            for name in ("open", "dup", "dup2", "pipe"):
                patched.setattr(os, name, no_new_number)
            app_secrets._forget_inherited_locks()
            with pytest.raises(OSError):
                os.fstat(kept)   # 물려받은 번호는 닫혔다(새 번호를 막아 둔 사이에 잰다 — 같은 번호를 다른 파일이 받기 전에)
        assert app_secrets._held_fds == set() and app_secrets._held == {}
        warnings =[record.getMessage() for record in caplog.records if record.name == "nabla.app_secrets"]
        assert warnings == ["a lock file inherited across fork could not be closed"]   # 닫힌 번호(gone)는 알리지 않는다
    finally:
        real_close(stubborn)


POSIX_FORK = pytest.mark.skipif(not hasattr(os, "fork"), reason="POSIX fork — Windows has no fork")


def _in_forked_child(probe, timeout=30.0):
    """`probe()` 를 fork 한 자식에서 돌려 그 결과(JSON 으로 옮길 수 있는 값)를 돌려준다. 자식은 `os._exit` 로 끝난다 — 부모의 with
    블록 · pytest 의 정리를 자식이 다시 돌지 않게. `timeout` 초 안에 답이 없으면(자식이 멈췄다) 자식을 죽이고 None 이다."""
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid == 0:   # 자식
        try:
            os.close(read_fd)
            try:
                answer = {"value": probe()}
            except BaseException as exc:   # 자식의 실패를 부모의 단언으로 가져온다
                answer = {"error": type(exc).__name__}
            os.write(write_fd, json.dumps(answer).encode("utf-8"))
        finally:
            os._exit(0)
    os.close(write_fd)
    data = b""
    deadline = time.monotonic() + timeout
    try:
        while True:
            ready, _, _ = select.select([read_fd], [], [], max(deadline - time.monotonic(), 0))
            if not ready:
                os.kill(pid, signal.SIGKILL)
                break
            chunk = os.read(read_fd, 65536)
            if not chunk:
                break
            data += chunk
    finally:
        os.close(read_fd)
        os.waitpid(pid, 0)
    if not data:
        return None
    answer = json.loads(data)
    assert "error" not in answer, answer
    return answer["value"]


@POSIX_FORK
@pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")
def test_a_forked_child_does_not_inherit_the_lock(fake_keyring, root):
    # 리뷰의 재현 — 부모가 잠금을 쥔 채 fork 하면 자식이 같은 스레드 id 와 기록을 물려받아 held() 가 참이었고, lock() 이 파일 잠금을
    # 비켜 다시 들어갔고, 쓰기의 문(_writer)까지 지났다. 파일 잠금 자체는 자식을 막는다.
    def probe():
        outcome = {"held": app_secrets.held("claude", root=root)}
        try:
            app_secrets.put("claude", "linear", "bearer", "from-the-child", root=root)
            outcome["put"] = "written"
        except LockNotHeld:
            outcome["put"] = "refused"
        try:
            with app_secrets.lock("claude", root=root, timeout=0.5):
                outcome["lock"] = "entered"
        except TimeoutError:
            outcome["lock"] = "waited"
        return outcome

    with app_secrets.lock("claude", root=root):
        child = _in_forked_child(probe)
        assert app_secrets.held("claude", root=root)   # 부모는 그대로 쥐고 있다
    assert child == {"held": False, "put": "refused", "lock": "waited"}
    with app_secrets.lock("claude", root=root, timeout=5):   # 자식이 끝난 뒤 부모가 놓은 잠금은 다시 잡힌다
        locked_again = app_secrets.held("claude", root=root)
    assert locked_again and fake_keyring.targets() == []


@POSIX_FORK
@pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")
@pytest.mark.parametrize("holder", ["another-thread", "the-forking-thread"])
def test_a_fork_while_the_guard_is_held_does_not_freeze_the_child(fake_keyring, root, holder):
    # 잠금 기록의 가드를 쥔 채 fork 하면 자식은 잠긴 가드를 물려받는다 — 자식에는 그것을 놓을 차례가 없다. 다른 스레드가 쥐고 있으면
    # fork 가 놓을 때까지 기다리고(`_fork_waits`), fork 하는 스레드 자신이 쥐고 있으면(다시 들어갈 수 있는 가드다) 자식이 가드를 새로
    # 둔다. 어느 쪽이든 자식의 held() 가 멈추지 않는다. 가드는 이 모듈 안의 것이라 시험이 직접 쥔다.
    def probe():
        return {"held": app_secrets.held("claude", root=root)}

    if holder == "the-forking-thread":
        with app_secrets._held_guard:
            child = _in_forked_child(probe, timeout=10)
    else:
        holding = threading.Event()

        def hold_the_guard_briefly():
            with app_secrets._held_guard:
                holding.set()
                time.sleep(0.5)

        thread = threading.Thread(target=hold_the_guard_briefly)
        thread.start()
        try:
            assert holding.wait(30)
            child = _in_forked_child(probe, timeout=10)
        finally:
            thread.join(30)
    assert child == {"held": False}, "the forked child froze on the inherited guard"


def test_the_lock_file_number_is_recorded_only_while_held(fake_keyring, root):
    # fork 한 자식이 /dev/null 로 돌릴 번호 — 잡은 동안만 적혀 있고, 다시 들어가도 하나다.
    assert app_secrets._held_fds == set()
    with app_secrets.lock("claude", root=root):
        with app_secrets.lock("claude", root=root):
            assert len(app_secrets._held_fds) == 1
    assert app_secrets._held_fds == set()
    with pytest.raises(RuntimeError):
        with app_secrets.lock("claude", root=root):
            raise RuntimeError("boom")
    assert app_secrets._held_fds == set()


_TAKE_LOCK = """
import sys
from backend import app_secrets
try:
    with app_secrets.lock(sys.argv[1], root=sys.argv[2], timeout=float(sys.argv[3])):
        print("entered", flush=True)
except TimeoutError:
    print("waited", flush=True)
"""


def _another_process_takes_the_lock(root, timeout):
    env = dict(os.environ, PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring")
    done = subprocess.run([sys.executable, "-c", _TAKE_LOCK, "claude", str(root), str(timeout)], cwd=REPO_ROOT, env=env,
                          capture_output=True, text=True, timeout=120)
    return done.stdout.strip() or done.stderr[-300:]


@POSIX_FORK
@pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")
def test_a_forked_child_that_leaves_the_block_keeps_the_parents_lock(fake_keyring, root):
    # 독립 검토의 재현 — 자식이 부모의 with 블록을 빠져나가면(놓기가 자식에서 돈다) 예전에는 나눠 가진 파일 설명자의 `flock` 이
    # 풀려, 부모가 아직 쥐고 있는 동안 다른 프로세스가 잠금을 잡았다.
    parent = os.getpid()
    try:
        with app_secrets.lock("claude", root=root):
            child = os.fork()
            if child:
                os.waitpid(child, 0)
                third = _another_process_takes_the_lock(root, 0.5)
                still_held = app_secrets.held("claude", root=root)
    finally:
        if os.getpid() != parent:   # 자식 — 블록을 빠져나온 뒤 여기서 끝낸다(pytest 의 정리를 다시 돌지 않게)
            os._exit(0)
    assert third == "waited" and still_held   # 부모가 쥔 동안 다른 프로세스는 기다린다
    assert _another_process_takes_the_lock(root, 10) == "entered"   # 부모가 놓은 뒤에는 잡는다


@POSIX_FORK
@pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")
@pytest.mark.parametrize("failure", ["devnull-open", "dup2"])
def test_a_forked_child_that_cannot_detach_the_lock_file_keeps_the_parents_lock(fake_keyring, root, monkeypatch, failure):
    # 리뷰의 재현 — 자식이 물려받은 잠금 파일 번호를 /dev/null 로 돌리려다 /dev/null 을 못 열거나(EMFILE) dup2 가 실패하면, 그 번호는
    # 부모와 같은 열린 파일 설명자를 그대로 가리켰다. 자식이 부모의 with 블록을 빠져나가며 놓자(`LOCK_UN`) 부모가 held() 로 아직 쥔
    # 동안 다른 프로세스가 잠금에 들어갔다. 이제 자식은 새 번호 없이 물려받은 번호를 닫기만 하고, 놓기 · 닫기는 그 파일을 연
    # 프로세스에서만 돈다 — 두 실패를 자식에 넣어도 다른 프로세스는 기다린다.
    parent = os.getpid()
    name, error = ("open", errno.EMFILE) if failure == "devnull-open" else ("dup2", errno.EBADF)
    real = getattr(os, name)

    def refused_in_the_child(*args, **kwargs):
        if os.getpid() != parent and (name == "dup2" or args[0] == os.devnull):
            raise OSError(error, os.strerror(error))
        return real(*args, **kwargs)

    monkeypatch.setattr(os, name, refused_in_the_child)
    try:
        with app_secrets.lock("claude", root=root):
            child = os.fork()
            if child:
                os.waitpid(child, 0)   # 자식은 부모의 블록을 빠져나간 뒤 끝났다
                still_held = app_secrets.held("claude", root=root)
                third = _another_process_takes_the_lock(root, 0.5)
    finally:
        if os.getpid() != parent:   # 자식 — 블록을 빠져나온 뒤 여기서 끝낸다(pytest 의 정리를 다시 돌지 않게)
            os._exit(0)
    assert still_held and third == "waited"   # 부모가 쥔 동안 다른 프로세스는 기다린다
    assert _another_process_takes_the_lock(root, 10) == "entered"


_HOLD_AND_FORK = """
import os, sys, time
from backend import app_secrets
with app_secrets.lock(sys.argv[1], root=sys.argv[2]):
    child = os.fork()
    if child == 0:   # 자식 — 블록을 빠져나가지 않고 살아 있기만 한다
        time.sleep(120)
        os._exit(0)
    print(f"held {child}", flush=True)
    time.sleep(120)
"""


@POSIX_FORK
def test_the_lock_is_freed_when_its_holder_dies_even_if_a_forked_child_lives(fake_keyring, root):
    # 독립 검토의 재현 — 잠금을 쥔 프로세스가 fork 한 자식은 같은 열린 파일 설명자를 쥐고 있어서, 예전에는 쥔 프로세스를 죽여도 자식이
    # 끝날 때까지 잠금이 풀리지 않았다("쥔 프로세스가 죽으면 OS 가 푼다" 와 어긋났다).
    env = dict(os.environ, PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring")
    holder = subprocess.Popen([sys.executable, "-c", _HOLD_AND_FORK, "claude", str(root)], cwd=REPO_ROOT, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    grandchild = None
    try:
        line = holder.stdout.readline().strip()
        assert line.startswith("held "), holder.stderr.read() if holder.poll() is not None else line
        grandchild = int(line.split()[1])
        with pytest.raises(TimeoutError):
            with app_secrets.lock("claude", root=root, timeout=0.5):
                pass
        holder.kill()   # 잠금을 쥔 프로세스가 죽는다
        holder.wait(30)
        os.kill(grandchild, 0)   # 그 프로세스가 fork 한 자식은 아직 살아 있다
        with app_secrets.lock("claude", root=root, timeout=10):
            app_secrets.put("claude", "linear", "bearer", "after", root=root)
    finally:
        if grandchild is not None:
            try:
                os.kill(grandchild, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if holder.poll() is None:
            holder.kill()
            holder.wait(30)
        holder.stdout.close()
        holder.stderr.close()
    assert app_secrets.get("claude", "linear", "bearer", root=root) == "after"


_HOLD_AND_FORK_WITH_NO_FILE_NUMBERS_LEFT = """
import os, resource, sys, time
from backend import app_secrets
parent = os.getpid()
with app_secrets.lock(sys.argv[1], root=sys.argv[2]):
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, hard))
    spare = []
    try:
        while True:
            spare.append(os.open(os.devnull, os.O_RDONLY))
    except OSError:
        pass
    child = os.fork()   # 자식은 남은 번호가 하나도 없이 시작한다
    if child:
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
        for fd in spare:
            os.close(fd)
        os.waitpid(child, 0)   # 자식은 부모의 블록을 빠져나간 뒤 끝났다
        print("held", flush=True)
        time.sleep(120)
if os.getpid() != parent:
    os._exit(0)
"""


def _popen_holder(script, root):
    env = dict(os.environ, PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring")
    return subprocess.Popen([sys.executable, "-c", script, "claude", str(root)], cwd=REPO_ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _end(holder, *others):
    for pid in others:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if holder.poll() is None:
        holder.kill()
        holder.wait(30)
    holder.stdout.close()
    holder.stderr.close()


@POSIX_FORK
def test_a_forked_child_with_no_file_numbers_left_keeps_the_parents_lock(fake_keyring, root):
    # 리뷰의 재현(실제 EMFILE) — 번호 상한을 낮추고 남은 번호를 다 쓴 채 fork 하면, 예전에는 자식의 at-fork 훅이 /dev/null 을 열지
    # 못했고(훅의 예외는 출력만 되고 자식은 그대로 돈다) 자식이 블록을 빠져나가며 부모의 잠금을 풀었다. 잠금만 쓴다(키링 없음).
    holder = _popen_holder(_HOLD_AND_FORK_WITH_NO_FILE_NUMBERS_LEFT, root)
    try:
        line = holder.stdout.readline().strip()
        assert line == "held", holder.stderr.read() if holder.poll() is not None else line
        assert _another_process_takes_the_lock(root, 0.5) == "waited"   # 쥔 프로세스가 아직 블록 안이다
        holder.kill()
        holder.wait(30)
        assert _another_process_takes_the_lock(root, 10) == "entered"
    finally:
        _end(holder)


_FORK_WHILE_THE_LOCK_FILE_OPENS = """
import io, os, sys, threading, time
from backend import app_secrets
opened, forked, grandchild = threading.Event(), threading.Event(), []


def fork_from_another_thread():
    opened.wait(30)
    pid = os.fork()   # 잠금 파일이 열린 뒤 · 그 번호가 적히기 전(fork 가 그 사이를 기다리면 적힌 뒤로 미뤄진다)
    if pid == 0:
        time.sleep(120)
        os._exit(0)
    grandchild.append(pid)
    forked.set()


def pause_after(real):
    def call(file, *args, **kwargs):
        result = real(file, *args, **kwargs)
        if str(file).endswith(".lock") and not opened.is_set():
            opened.set()
            forked.wait(1.0)   # 그 사이에 다른 스레드가 fork 하게 둔다 — fork 가 기다리고 있으면 1 초 뒤 그냥 돌아간다
        return result
    return call


os.open, io.open = pause_after(os.open), pause_after(io.open)
threading.Thread(target=fork_from_another_thread, daemon=True).start()
with app_secrets.lock(sys.argv[1], root=sys.argv[2]):
    forked.wait(30)
    print(f"held {grandchild[0]}", flush=True)
    time.sleep(120)
"""


@POSIX_FORK
def test_a_fork_while_the_lock_file_opens_leaves_the_child_no_copy_of_the_lock(fake_keyring, root):
    # 잠금 파일을 연 뒤 그 번호를 적기 전에 다른 스레드가 fork 하면, 자식은 적히지 않은 번호를 물려받아 닫지 못했다 — 그 번호에 잡힌
    # 잠금이 쥔 프로세스가 죽은 뒤에도 자식이 살아 있는 동안 남았다. fork 는 이제 열기와 적기가 끝나기를 기다린다(`_fork_waits`).
    holder = _popen_holder(_FORK_WHILE_THE_LOCK_FILE_OPENS, root)
    grandchild = None
    try:
        line = holder.stdout.readline().strip()
        assert line.startswith("held "), holder.stderr.read() if holder.poll() is not None else line
        grandchild = int(line.split()[1])
        assert _another_process_takes_the_lock(root, 0.5) == "waited"
        holder.kill()   # 잠금을 쥔 프로세스가 죽는다
        holder.wait(30)
        os.kill(grandchild, 0)   # 그 프로세스가 fork 한 자식은 아직 살아 있다
        assert _another_process_takes_the_lock(root, 10) == "entered"
    finally:
        _end(holder, *([grandchild] if grandchild else []))


_HOLD_LOCK = """
import sys, time
from backend import app_secrets
with app_secrets.lock(sys.argv[1], root=sys.argv[2]):
    print("held", flush=True)
    time.sleep(120)
"""


def test_the_lock_excludes_another_process_and_is_freed_when_it_dies(fake_keyring, root):
    # 잠금은 키링을 만지지 않는다 — 자식은 허용 목록 밖 백엔드(봉인의 셋째 겹)를 물려받고 잠금 파일만 쥔다.
    env = dict(os.environ, PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring")
    child = subprocess.Popen([sys.executable, "-c", _HOLD_LOCK, "claude", str(root)], cwd=REPO_ROOT, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = child.stdout.readline().strip()
        assert line == "held", child.stderr.read() if child.poll() is not None else line
        with pytest.raises(TimeoutError):
            with app_secrets.lock("claude", root=root, timeout=0.5):
                pass
        child.kill()   # 쥔 프로세스가 죽으면 OS 가 푼다
        child.wait(30)
        with app_secrets.lock("claude", root=root, timeout=10):
            app_secrets.put("claude", "linear", "bearer", "after", root=root)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(30)
        child.stdout.close()
        child.stderr.close()
    assert app_secrets.get("claude", "linear", "bearer", root=root) == "after"


def test_concurrent_puts_never_leave_a_torn_value(fake_keyring, root):
    values = [f"{i}-" + chr(ord("a") + i) * 2600 for i in range(3)]   # 서로 다른 세 조각짜리
    reads, failures = [], []

    def writer(value):
        try:
            for _ in range(4):
                locked.put("claude", "linear", "oauth_tokens", value, root=root)
        except BaseException as exc:   # 스레드의 실패를 시험으로 가져온다
            failures.append(type(exc).__name__)

    def reader():
        try:
            for _ in range(8):
                reads.append(app_secrets.get("claude", "linear", "oauth_tokens", root=root))
        except BaseException as exc:
            failures.append(type(exc).__name__)

    threads = [threading.Thread(target=writer, args=(v,)) for v in values] + [threading.Thread(target=reader) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert not failures and not any(thread.is_alive() for thread in threads)
    assert reads and all(read is None or read in values for read in reads)
    assert app_secrets.get("claude", "linear", "oauth_tokens", root=root) in values
    head = _head(root, "claude", "linear", "oauth_tokens")
    assert [t for t in fake_keyring.targets() if t.startswith(head)] == [head, f"{head}:1", f"{head}:2", f"{head}:3"]
    assert not [t for t in fake_keyring.targets() if "@" in t]


# ── 입력 · 값이 문장 · 로그로 새지 않는다 ────────────────────────────────────

INVALID_CALLS = {
    "agent-colon": lambda r: app_secrets.put(CANARY + ":x", "linear", "bearer", "v", root=r),
    "agent-upper": lambda r: app_secrets.get(CANARY, "linear", "bearer", root=r),
    "app": lambda r: app_secrets.put("claude", CANARY, "bearer", "v", root=r),
    "app-reserved": lambda r: app_secrets.put("claude", "_index", "bearer", "v", root=r),
    "field": lambda r: app_secrets.put("claude", "linear", CANARY, "v", root=r),
    "field-upper": lambda r: app_secrets.has("claude", "linear", "Bearer", root=r),
    "value-empty": lambda r: app_secrets.put("claude", "linear", "bearer", "", root=r),
    "value-nul": lambda r: app_secrets.put("claude", "linear", "bearer", CANARY + "\x00", root=r),
    "value-large": lambda r: app_secrets.put("claude", "linear", "bearer", CANARY * 2000, root=r),
    "value-surrogate": lambda r: app_secrets.put("claude", "linear", "bearer", "\ud800" + CANARY, root=r),
    "value-type": lambda r: app_secrets.put("claude", "linear", "bearer", 12345, root=r),
    "delete": lambda r: app_secrets.delete("claude", "linear", CANARY, root=r),
    "delete-all": lambda r: app_secrets.delete_all(CANARY, "linear", root=r),
    "delete-agent": lambda r: app_secrets.delete_agent(CANARY, root=r),
    "fields": lambda r: app_secrets.fields("claude", CANARY, root=r),
    "apps": lambda r: app_secrets.apps(CANARY, root=r),
    "header-field": lambda r: app_secrets.header_field(CANARY),
    "env-field": lambda r: app_secrets.env_field(CANARY),
}


@pytest.mark.parametrize("name", sorted(INVALID_CALLS))
def test_invalid_input_is_refused_without_echoing_it(fake_keyring, root, name):
    with pytest.raises(ValueError) as caught:
        INVALID_CALLS[name](root)
    assert CANARY not in str(caught.value) and CANARY not in repr(caught.value)
    # 짝 없는 서로게이트의 UnicodeEncodeError 는 `.object` 에 값 전체를 든다 — 고리로 따라가지 않는다.
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert fake_keyring.calls == []


OPERATIONS = {
    "put": lambda r: locked.put("claude", "linear", "bearer", "v", root=r),
    "get": lambda r: app_secrets.get("claude", "linear", "bearer", root=r),
    "has": lambda r: app_secrets.has("claude", "linear", "bearer", root=r),
    "delete": lambda r: locked.delete("claude", "linear", "bearer", root=r),
    "fields": lambda r: app_secrets.fields("claude", "linear", root=r),
    "apps": lambda r: app_secrets.apps("claude", root=r),
    "delete_all": lambda r: locked.delete_all("claude", "linear", root=r),
    "delete_agent": lambda r: locked.delete_agent("claude", root=r),
}


@pytest.mark.parametrize("name", sorted(OPERATIONS))
def test_a_failing_keyring_reports_unavailable_without_chaining(fake_keyring, root, name):
    fake_keyring.broken = True
    with pytest.raises(SecureStorageUnavailable) as caught:
        OPERATIONS[name](root)
    error = caught.value
    assert str(error) == app_secrets.UNAVAILABLE_MESSAGE
    # `from None` 은 표시만 끄고 백엔드 예외를 `__context__` 에 남긴다 — 둘 다 비어 있어야 한다.
    assert error.__cause__ is None and error.__context__ is None


def test_values_never_reach_the_log(fake_keyring, root, caplog):
    caplog.set_level(logging.DEBUG)
    secret = "Canary-Value-" + "q" * 2600
    locked.put("claude", "linear", "oauth_tokens", secret, root=root)
    assert app_secrets.get("claude", "linear", "oauth_tokens", root=root) == secret
    _drop(fake_keyring, _head(root, "claude", "linear", "oauth_tokens") + ":2")
    assert app_secrets.get("claude", "linear", "oauth_tokens", root=root) is None
    locked.put("claude", "linear", "oauth_tokens", secret + "-2", root=root)
    locked.delete_all("claude", "linear", root=root)
    assert caplog.records   # 끊긴 값의 경고 한 줄은 남는다 — 그 줄에도 값이 없어야 한다
    assert "Canary-Value" not in caplog.text
    for record in caplog.records:
        assert "Canary-Value" not in record.getMessage()
        assert all("Canary-Value" not in str(arg) for arg in (record.args or ()))


# ── 백엔드 허용 목록 ─────────────────────────────────────────────────────

def _lookalike(module, name):
    return type(name, (), {"__module__": module})()


@pytest.mark.parametrize("make", [
    lambda: importlib.import_module("keyring.backends.fail").Keyring(),
    lambda: importlib.import_module("keyring.backends.null").Keyring(),
    lambda: _lookalike("keyrings.alt.file", "PlaintextKeyring"),
    lambda: _lookalike("keyrings.alt.file", "EncryptedKeyring"),
    lambda: _lookalike("keyrings.alt.Windows", "WinVaultKeyring"),
    lambda: _lookalike("keyring.backends.Windows", "RegistryKeyring"),
    lambda: object(),
], ids=["fail", "null", "alt-plaintext", "alt-encrypted", "alt-windows-lookalike", "unknown-windows-class", "object"])
def test_backends_outside_the_list_are_refused(make):
    with pytest.raises(SecureStorageUnavailable):
        app_secrets._resolve_backend(make())


def test_a_subclass_of_an_allowed_backend_is_refused():
    from keyring.backend import KeyringBackend
    from keyring.backends import macOS

    class Imitation(macOS.Keyring):
        pass

    try:
        with pytest.raises(SecureStorageUnavailable):
            app_secrets._resolve_backend(Imitation())
    finally:
        KeyringBackend._classes.discard(Imitation)   # 라이브러리의 백엔드 목록에 남기지 않는다


@pytest.mark.parametrize("module, name, kind", [
    ("keyring.backends.macOS", "Keyring", "macos"),
    ("keyring.backends.SecretService", "Keyring", "secret_service"),
    ("keyring.backends.libsecret", "Keyring", "secret_service"),
])
def test_keychain_and_secret_service_are_used_as_they_are(module, name, kind):
    current = getattr(importlib.import_module(module), name)()
    assert app_secrets._resolve_backend(current) is current
    assert app_secrets._ALLOWED_BACKENDS[f"{module}.{name}"] == kind


@WINDOWS
def test_windows_credential_manager_is_pinned_to_this_pc():
    from keyring.backends import Windows

    current = Windows.WinVaultKeyring()
    assert current.persist == Windows.win32cred.CRED_PERSIST_ENTERPRISE
    resolved = app_secrets._resolve_backend(current)
    assert type(resolved) is Windows.WinVaultKeyring and resolved is not current
    assert resolved.persist == Windows.win32cred.CRED_PERSIST_LOCAL_MACHINE == 2
    assert current.persist == Windows.win32cred.CRED_PERSIST_ENTERPRISE   # 넘겨받은 것은 그대로


@WINDOWS
def test_a_persist_environment_override_does_not_win(monkeypatch):
    from keyring.backends import Windows

    monkeypatch.setenv("KEYRING_PROPERTY_PERSIST", "enterprise")
    resolved = app_secrets._resolve_backend(Windows.WinVaultKeyring())
    assert resolved.persist == Windows.win32cred.CRED_PERSIST_LOCAL_MACHINE


def test_a_chain_uses_only_its_allowed_member(monkeypatch):
    from keyring.backends import chainer, fail, macOS

    keychain = macOS.Keyring()
    monkeypatch.setattr(chainer.ChainerBackend, "backends", [_lookalike("keyrings.alt.file", "PlaintextKeyring"),
                                                            keychain, fail.Keyring()])
    assert app_secrets._resolve_backend(chainer.ChainerBackend()) is keychain


@WINDOWS
def test_a_chain_with_credential_manager_is_pinned_too(monkeypatch):
    from keyring.backends import Windows, chainer

    monkeypatch.setattr(chainer.ChainerBackend, "backends", [_lookalike("keyrings.alt.file", "PlaintextKeyring"),
                                                            Windows.WinVaultKeyring()])
    resolved = app_secrets._resolve_backend(chainer.ChainerBackend())
    assert type(resolved) is Windows.WinVaultKeyring
    assert resolved.persist == Windows.win32cred.CRED_PERSIST_LOCAL_MACHINE


def test_a_chain_without_an_allowed_member_is_refused(monkeypatch):
    from keyring.backends import chainer, fail

    monkeypatch.setattr(chainer.ChainerBackend, "backends", [_lookalike("keyrings.alt.file", "PlaintextKeyring"),
                                                            fail.Keyring()])
    with pytest.raises(SecureStorageUnavailable):
        app_secrets._resolve_backend(chainer.ChainerBackend())


def test_a_chain_that_cannot_list_its_members_is_refused(monkeypatch):
    from keyring.backends import chainer

    class Unlistable:
        def __iter__(self):
            raise RuntimeError("discovery failed")

    monkeypatch.setattr(chainer.ChainerBackend, "backends", Unlistable())
    with pytest.raises(SecureStorageUnavailable) as caught:
        app_secrets._resolve_backend(chainer.ChainerBackend())
    assert caught.value.__cause__ is None and caught.value.__context__ is None


def test_available_and_backend_name_with_the_sealed_keyring(fake_keyring):
    assert app_secrets.available() is True
    assert app_secrets.backend_name() == "hermetic"
    assert fake_keyring.calls == []   # 고르기만 한다 — 항목을 읽거나 써 보지 않는다


@pytest.mark.parametrize("error", [SecureStorageUnavailable(), RuntimeError("x"), AssertionError("x"), ImportError("x")],
                         ids=["unavailable", "runtime", "assertion", "import"])
def test_available_and_backend_name_never_raise(monkeypatch, error):
    def broken():
        raise error

    monkeypatch.setattr(app_secrets, "_load_backend", broken)
    assert app_secrets.available() is False
    assert app_secrets.backend_name() is None


@pytest.mark.parametrize("module, name, kind", [
    ("keyring.backends.Windows", "WinVaultKeyring", "windows"),
    ("keyring.backends.macOS", "Keyring", "macos"),
    ("keyring.backends.SecretService", "Keyring", "secret_service"),
])
def test_backend_name_names_the_allowed_backends(monkeypatch, module, name, kind):
    current = getattr(importlib.import_module(module), name)()   # 만들기만 한다 — 메서드는 부르지 않는다
    monkeypatch.setattr(app_secrets, "_load_backend", lambda: current)
    assert app_secrets.backend_name() == kind


@pytest.mark.parametrize("chosen", ["keyring.backends.fail.Keyring", "keyring.backends.null.Keyring",
                                    "nabla_missing_keyring_module.Keyring"], ids=["fail", "null", "missing"])
def test_an_environment_chosen_backend_outside_the_list_is_refused(chosen):
    # 봉인되지 않은 `_load_backend` 를 새 프로세스에서 — keyring 이 `PYTHON_KEYRING_BACKEND` 로 고른 백엔드를 허용 목록이 거절한다.
    # 그 변수가 늘 있어 라이브러리가 실제 백엔드를 찾아 나서지 않는다(봉인의 셋째 겹과 같은 값 · 같은 길).
    env = dict(os.environ, PYTHON_KEYRING_BACKEND=chosen)
    code = "from backend import app_secrets; print(app_secrets.available(), app_secrets.backend_name())"
    result = subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["False", "None"]


# ── 라이브러리 고정 — keyring 판을 올리면 여기서 다시 잰다 ──────────────────────

def _method_source(module, class_name, method):
    text = Path(module.__file__).read_text(encoding="utf-8")   # 봉인이 바꿔 끼운 메서드가 아니라 디스크의 원래 소스
    for node in ast.parse(text).body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == method:
                    return ast.get_source_segment(text, item)
    raise AssertionError(f"{class_name}.{method} is gone from {module.__name__}")


@WINDOWS
def test_the_windows_backend_still_behaves_as_this_module_assumes():
    from keyring.backends import Windows

    assert importlib.metadata.version("keyring").split(".")[0] == "25"   # pyproject 의 `<26` 과 같은 판 줄
    # 보존 범위는 인스턴스 속성으로 CredWrite 에 간다 — 그래서 새 인스턴스에 고정하면 이 PC 범위가 된다.
    assert "Persist=self.persist" in _method_source(Windows, "WinVaultKeyring", "_set_password")
    # 기본은 로밍 프로필을 따라가는 ENTERPRISE 다 — 고정할 까닭.
    assert Windows.WinVaultKeyring().persist == Windows.win32cred.CRED_PERSIST_ENTERPRISE
    # 같은 대상에 다시 쓰면 앞 값을 `<user>@<대상>` 으로 옮긴다 — 그래서 쓰기 전에 지운다(봉인의 가짜도 이것을 흉내 낸다).
    setter = _method_source(Windows, "WinVaultKeyring", "set_password")
    assert "self._read_credential(service)" in setter and "_compound_name(" in setter
    assert "{username}@{service}" in _method_source(Windows, "WinVaultKeyring", "_compound_name")
    # 지우기는 대상과 그 사본을 다 지운다 — 그래서 지우고 쓰면 사본이 남지 않는다.
    assert "for target in service, compound" in _method_source(Windows, "WinVaultKeyring", "delete_password")
    # 비밀은 UTF-16 으로 담긴다 — 2,560 바이트가 1,280 단위인 까닭.
    assert "only writes credentials in UTF-16" in Path(Windows.__file__).read_text(encoding="utf-8")
