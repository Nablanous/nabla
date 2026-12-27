"""Codex 의 로그인 방식 구절 - 비용 문이 구독과 종량을 가르는 단 하나의 입력 (Nebula N1 design §6.2, 밀폐).

`codex login status` 의 출력에는 API 키의 가린 꼬리가 실릴 수 있다. 이 모듈은 출력의 첫 줄이 **알려진 방식 구절**(`Logged in using ChatGPT` · `Logged in using an API key`)로 시작하는지만
대조하고 이름 하나(`chatgpt` · `api_key`)만 돌려준다 - 나머지 글자는 읽은 즉시 버리고 결과 · 캐시 · 로그 어디에도 남기지 않는다. 구절은 공식 문서의 표현이라 이 PC 의 CLI 로 확인한 값이 아니다 -
판이 바뀌어 구절이 맞지 않으면 방식을 모르는 것이고 비용 문은 그것을 종량으로 다룬다(모름 = 종량).
"""
from __future__ import annotations
from _optional import needs_seed_roster

import json
import logging
import subprocess
from pathlib import Path

import pytest

from backend import harness_catalog, roster, spend_gate as gate, storage
from backend.accounts import identity

CANARY = "sk-canary-tail-0123456789"


class Codex:
    """`_run_status` 자리 - 표준 출력 · 표준 오류 · 종료 코드를 시험이 정한다. 부른 횟수를 센다."""

    def __init__(self, stdout="", stderr="", code=0):
        self.stdout, self.stderr, self.code, self.calls = stdout, stderr, code, 0

    def __call__(self, vendor, exe, folder):
        self.calls += 1
        return subprocess.CompletedProcess([exe], self.code, self.stdout, self.stderr)


@pytest.fixture
def codex(monkeypatch, tmp_path):
    fake = Codex()
    monkeypatch.setattr(identity, "_run_status", fake)
    monkeypatch.setattr(harness_catalog, "installed_path", lambda cmd: f"C:/fake/{cmd}.exe")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    (tmp_path / "home").mkdir(exist_ok=True)
    identity.clear_cache()
    return fake


def method_of(fake, **kw):
    for key, value in kw.items():
        setattr(fake, key, value)
    identity.clear_cache()
    got = identity.status("codex")
    return None if got is None else (got["logged_in"], got["auth_method"])


@pytest.mark.parametrize("stdout,stderr,expected", [
    ("Logged in using ChatGPT\n", "", (True, "chatgpt")),
    ("", "Logged in using ChatGPT\n", (True, "chatgpt")),                                    # 표준 오류에 말하는 판
    (f"Logged in using an API key - {CANARY}\n", "", (True, "api_key")),
    ("", f"Logged in using an API key - {CANARY}\n", (True, "api_key")),
    ("  \nLogged in using ChatGPT", "", (True, "chatgpt")),                                  # 앞의 빈 줄 · 공백은 걷는다
    ("Logged in using SSO (Example Corp)\n", "", (True, None)),                              # 모르는 방식 - 로그인은 했지만 방식은 모른다
    ("", "", (True, None)),
    ("logged in using chatgpt", "", (True, None)),                                         # 대소문자가 다른 구절은 구절이 아니다
    ("Welcome back! Logged in using ChatGPT", "", (True, None)),                            # 첫 줄이 구절로 시작하지 않으면 읽지 않는다
    ("Something else\n", "Logged in using ChatGPT\n", (True, None)),                        # 비지 않은 첫 스트림이 구절이 아니면 모름이다
])
def test_the_first_line_decides_the_method_by_phrase_only(codex, stdout, stderr, expected):
    assert method_of(codex, stdout=stdout, stderr=stderr, code=0) == expected


def test_a_failed_status_is_logged_out_with_no_method_even_if_the_text_names_one(codex):
    assert method_of(codex, stdout="Logged in using ChatGPT", stderr="", code=1) == (False, None)
    assert method_of(codex, stdout="", stderr="Not logged in", code=1) == (False, None)


def test_an_unexpected_exit_code_is_unknown_not_a_guess(codex):
    identity.clear_cache()
    codex.stdout, codex.code = "Logged in using ChatGPT", 2
    assert identity.status("codex") is None


def test_nothing_after_the_phrase_reaches_the_result_the_cache_or_the_log(codex, caplog):
    codex.stdout = f"Logged in using an API key - {CANARY}\nsecond line {CANARY}\n"
    codex.stderr = f"stderr tail {CANARY}"
    identity.clear_cache()
    with caplog.at_level(logging.DEBUG):
        got = identity.status("codex")
    assert got["auth_method"] == "api_key"
    assert CANARY not in json.dumps(got) and CANARY not in repr(identity._cache) and CANARY not in caplog.text
    assert set(got) == {"logged_in", "auth_method", "email", "org", "plan", "checked_at"} and got["email"] is None


def test_only_the_first_sixty_four_characters_are_looked_at():
    long_prefix = " " * 3 + "x" * 80 + "Logged in using ChatGPT"
    assert identity._codex_method(long_prefix) is None
    assert identity._codex_method("Logged in using ChatGPT" + "y" * 5000) == "chatgpt"
    assert identity._codex_method(None, 7, b"Logged in using ChatGPT") is None                # 문자열이 아닌 것은 무시한다
    assert identity._parse_codex(0, "Logged in using an API key", "") == {"logged_in": True, "auth_method": "api_key", "email": None, "org": None, "plan": None}
    assert identity._parse_codex(1, "Logged in using ChatGPT", "")["auth_method"] is None
    assert identity._parse_codex(7) is None


def test_the_method_is_cached_like_the_rest_of_the_status(codex):
    codex.stdout = "Logged in using ChatGPT"
    identity.clear_cache()
    assert identity.status("codex")["auth_method"] == "chatgpt" and identity.status("codex")["auth_method"] == "chatgpt"
    assert codex.calls == 1
    assert identity.status("codex", cached_only=True)["auth_method"] == "chatgpt"


# ═══ 비용 문의 분류가 이 값을 읽는다 ═════════════════════════════════════════
def codex_pair_and_entry():
    entry = next(m for m in storage.list_models() if m["id"] == "codex")
    return gate.make_pair(agent_id="codex", harness="codex", model=gate.effective_model(entry)), entry


@pytest.mark.parametrize("stdout,expected", [
    ("Logged in using ChatGPT", ("subscription", "official_status")),
    (f"Logged in using an API key - {CANARY}", ("metered", "official_status")),
    ("Logged in using SSO", ("metered", "unknown")),                                          # 방식을 모르면 종량이다
    ("", ("metered", "unknown")),
])
@needs_seed_roster
def test_the_cost_gate_classifies_a_codex_agent_by_the_login_method(codex, stdout, expected):
    pair, entry = codex_pair_and_entry()
    codex.stdout = stdout
    identity.clear_cache()
    got = gate.classify_pair(pair, entry)
    assert (got["class"], got["basis"]) == expected


@needs_seed_roster
def test_a_codex_agent_with_no_working_status_command_is_metered_unknown(monkeypatch):
    pair, entry = codex_pair_and_entry()
    identity.clear_cache()                                                                     # conftest 가 상태 명령을 봉인한다 - 모르는 것은 종량이다
    got = gate.classify_pair(pair, entry)
    assert (got["class"], got["basis"]) == ("metered", "unknown")
    assert roster.get_agent("codex") is not None                                              # 로스터 에이전트는 있다 - 분류가 증거 없음으로 떨어진 것이다
