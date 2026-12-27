"""자격증명 라우팅 — 등록 자리에서 받은 키가 그 런타임이 읽는 파일로 간다.

**실 dotenv 를 안 건드린다.** 두 저장소를 전부 tmp 로 돌린다 — 안 그러면 이 테스트가
`~/nabla/.env` 와 `~/.dsh/.env` 를 실제로 편집한다.

여기서 잠그는 것은 넷이다: 어디로 가나 · 값이 새어 나가지 않나 · 남의 줄을 살려 두나 ·
**개행이 LF 인가**(Windows 에서 이걸 안 잡으면 남의 파서에 CRLF 를 먹인다).
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from backend import availability, env
from backend import credentials as cr


@pytest.fixture
def stores(tmp_path, monkeypatch):
    """두 저장소를 tmp 로. dsh 쪽은 dsh 자신의 규칙(`DSH_HOME`)을 그대로 탄다."""
    nabla = tmp_path / "repo"
    nabla.mkdir()
    dsh = tmp_path / "dsh-home"
    monkeypatch.setattr(cr.storage, "root", lambda: nabla)
    monkeypatch.setenv("DSH_HOME", str(dsh))
    return {"nabla": nabla / ".env", "dsh": dsh / ".env"}


# ── 라우팅 ────────────────────────────────────────────────────────────
def test_each_runtime_goes_to_the_store_that_actually_reads_it():
    assert cr.store_for("dsh") == cr.STORE_DSH
    assert cr.store_for("openai_compat") == cr.STORE_NABLA


def test_a_subscription_cli_needs_no_key_at_all():
    """구독 CLI 는 자기 OAuth 를 쓴다 — 키 칸을 띄우면 그 자체가 거짓말이다."""
    assert cr.store_for("cli") is None
    assert cr.store_for(None) is None


def test_the_two_stores_are_different_files(stores):
    assert cr.store_path("nabla") == stores["nabla"]
    assert cr.store_path("dsh") == stores["dsh"]


def test_an_unknown_store_is_refused_not_guessed(stores):
    with pytest.raises(cr.CredentialError):
        cr.store_path("somewhere-else")


# ── 쓰기 ──────────────────────────────────────────────────────────────
def test_a_key_lands_in_the_file_its_runtime_reads(stores):
    cr.put("dsh", "ANTHROPIC_API_KEY", "sk-ant-0123456789abcd")
    assert "ANTHROPIC_API_KEY=sk-ant-0123456789abcd" in stores["dsh"].read_text(encoding="utf-8")
    assert not stores["nabla"].exists()          # 저쪽에는 안 생긴다


def test_the_value_never_comes_back_out(stores):
    out = cr.put("dsh", "ANTHROPIC_API_KEY", "sk-ant-0123456789abcd")
    assert "sk-ant-0123456789abcd" not in repr(out)
    assert out["masked"].endswith("abcd") and out["masked"].startswith("•")
    st = cr.status("dsh", "ANTHROPIC_API_KEY")
    assert "sk-ant-0123456789abcd" not in repr(st)
    assert st["configured"] is True and st["source"] == "file"


def test_a_short_value_does_not_even_leak_its_length(stores):
    cr.put("dsh", "SHORT_KEY", "abc")
    assert cr.status("dsh", "SHORT_KEY")["masked"] == "•" * 8


def test_the_path_is_reported_because_it_may_be_outside_the_repo(stores):
    """사용자 홈이 편집되는 것을 모른 채 저장하게 두지 않는다."""
    out = cr.put("dsh", "ANTHROPIC_API_KEY", "sk-ant-0123456789abcd")
    assert out["path"] == str(stores["dsh"])


# ── 안전 ──────────────────────────────────────────────────────────────
def test_an_arbitrary_name_cannot_be_planted_in_someone_elses_dotenv(stores):
    """이름이 임의 문자열이면 남의 dotenv 에 아무 줄이나 심는 길이 열린다."""
    for bad in ("lower_case", "HAS SPACE", "9LEADING", "WITH-DASH", ""):
        with pytest.raises(cr.CredentialError):
            cr.put("dsh", bad, "x")


def test_a_pasted_line_break_is_refused_before_it_breaks_the_file(stores):
    with pytest.raises(cr.CredentialError):
        cr.put("dsh", "ANTHROPIC_API_KEY", "sk-ant-aaa\nEVIL=1")
    assert not stores["dsh"].exists()


def test_lines_we_do_not_own_survive(stores):
    """통째로 다시 쓰면 사용자가 손으로 넣은 것과 주석이 사라진다."""
    stores["dsh"].parent.mkdir(parents=True, exist_ok=True)
    stores["dsh"].write_text("# my notes\nDEEPSEEK_API_KEY=keep-me\n",
                             encoding="utf-8", newline="\n")
    cr.put("dsh", "ANTHROPIC_API_KEY", "sk-ant-0123456789abcd")
    body = stores["dsh"].read_text(encoding="utf-8")
    assert "# my notes" in body
    assert "DEEPSEEK_API_KEY=keep-me" in body


def test_the_file_stays_lf_even_on_windows(stores):
    """`newline` 을 빼면 파이썬이 개행을 os.linesep 으로 번역한다 — 남의 파서 몫이 아니다."""
    cr.put("dsh", "ANTHROPIC_API_KEY", "sk-ant-0123456789abcd")
    assert b"\r\n" not in stores["dsh"].read_bytes()


# ── os.environ 경계 ───────────────────────────────────────────────────
def test_the_dsh_store_deliberately_leaves_the_process_environment_alone(stores, monkeypatch):
    """환경변수로 공급하면 dsh Web UI 가 이후 키 저장을 거부한다(read-only 공급으로 읽는다)."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    cr.put("dsh", "ANTHROPIC_API_KEY", "sk-ant-0123456789abcd")
    import os

    assert "ANTHROPIC_API_KEY" not in os.environ


def test_the_nabla_store_takes_effect_without_a_restart(stores, monkeypatch):
    """`.env` 만 고치면 load_env 의 1회 로드 가드 때문에 재시작 전까지 안 먹는다."""
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.delenv("OPENAI_API_KEY")                  # put 이 os.environ 에 직접 쓴다 — 끝에 원래 값(또는 없음)으로 되돌린다
    monkeypatch.setattr(env, "_NABLA_NAMES", set(env._NABLA_NAMES))
    cr.put("nabla", "OPENAI_API_KEY", "sk-fixture-0123456789abcd")
    import os

    assert os.environ["OPENAI_API_KEY"] == "sk-fixture-0123456789abcd"


def test_saving_or_dropping_a_nabla_key_forgets_only_the_quick_checks(stores, monkeypatch):
    """S19(키 저장 지연, S17 carry) — Nabla 저장소에 키를 넣거나 빼면 15초 가용성 판정만 잊는다. 저장 직후 그 키의 모델이 판정을
    기다리지 않고 켜지고, 지운 직후 꺼진다. 인증 프로브 캐시와 그 세대는 그대로다 — 프로브는 `clean_env` 위에서 돌아 키를 못 보므로
    로그인 판정을 비우면 카드들이 최대 10초짜리 프로브를 다시 띄울 뿐이다. 본은 `test_api_keys.py` 의 라우트 시험이다."""
    monkeypatch.setenv("XAI_API_KEY", "x")
    monkeypatch.delenv("XAI_API_KEY")                     # put 이 os.environ 에 직접 쓴다 — 끝에 원래 값(또는 없음)으로 되돌린다
    monkeypatch.setattr(env, "_NABLA_NAMES", set(env._NABLA_NAMES))      # put 의 mark_nabla 가 다른 시험으로 새지 않게
    xai = {"id": "xai-key-test", "interface": "api", "provider": "xai",
           "api": {"format": "openai_compat", "base_url": "https://api.x.ai/v1", "model": "m", "api_key_env": "XAI_API_KEY"}}
    # 15초 판정 캐시에 든다 — 저장이 이것을 잊지 않으면 방금 넣은 키의 모델이 15초 동안 꺼져 보인다
    assert availability.check_availability(xai) == (False, "No API key (add XAI_API_KEY in Settings › API keys)")
    signed_in = (time.monotonic(), True, "")
    monkeypatch.setitem(availability._probe_cache, "grok-cli", signed_in)        # 카드가 채워 둔 로그인 캐시
    generation = availability._probe_generation

    cr.put(cr.STORE_NABLA, "XAI_API_KEY", "xai-saved-fixture-1234")
    assert availability.check_availability(xai) == (True, "API available")
    assert availability._probe_cache.get("grok-cli") == signed_in and availability._probe_generation == generation
    cr.drop(cr.STORE_NABLA, "XAI_API_KEY")
    assert availability.check_availability(xai)[0] is False
    assert availability._probe_cache.get("grok-cli") == signed_in and availability._probe_generation == generation


def test_a_live_shell_export_is_reported_as_env_not_file(stores, monkeypatch):
    """지웠는데 왜 그대로냐 — 출처를 안 보여 주면 그 질문에 답할 수 없다."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-the-shell-9999")
    st = cr.status("nabla", "OPENAI_API_KEY")
    assert st["configured"] is True and st["source"] == "env"


def test_the_dsh_store_does_not_read_our_own_environment(stores, monkeypatch):
    """우리 프로세스 환경은 dsh 의 자격증명과 무관하다 — 보면 화면이 거짓 초록을 띄운다."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ours-not-dshs")
    assert cr.status("dsh", "ANTHROPIC_API_KEY")["configured"] is False


# ── 지우기 ────────────────────────────────────────────────────────────
def test_dropping_a_key_removes_its_line(stores):
    cr.put("dsh", "ANTHROPIC_API_KEY", "sk-ant-0123456789abcd")
    out = cr.drop("dsh", "ANTHROPIC_API_KEY")
    assert out["removed"] is True
    assert "ANTHROPIC_API_KEY" not in stores["dsh"].read_text(encoding="utf-8")


def test_dropping_something_that_was_never_there_is_not_a_change(stores):
    assert cr.drop("dsh", "NEVER_SET_KEY")["removed"] is False


def test_the_runtime_route_and_the_status_read_the_same_store(stores):
    """런타임으로 고른 저장소(`store_for`)의 상태(`status`)가 방금 넣은 키를 본다. 빈 이름은 상태를 묻기 전에 이름 판정(`is_env_name`)이
    거른다(`agent_status.key_status` 가 그렇게 부른다)."""
    cr.put("dsh", "ANTHROPIC_API_KEY", "sk-ant-0123456789abcd")
    st = cr.status(cr.store_for("dsh"), "ANTHROPIC_API_KEY")
    assert st["store"] == cr.STORE_DSH and st["configured"] is True
    assert cr.is_env_name("") is False
