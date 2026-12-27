"""자식 프로세스 환경에서 Nabla 의 비밀을 벗긴다 — `*_API_KEY` 만이 아니다 (A-8, D117).

2026-09-25 감사: `clean_env` 는 `*_API_KEY` 만 벗겨서 `.env` 의 `NABLA_DATABASE_URL`(로컬 Postgres 비밀번호를
품는다)이 모든 CLI 자식(`--dangerously-skip-permissions` 포함)·PTY 에 실렸고, MCP 토큰(`GITHUB_TOKEN` 류)도
설정 화면에 저장하는 순간 같은 길을 탔다. 인증·목록 프로브는 `os.environ` 을 통째로 넘겼다. 사용자가 셸에서
직접 설정한 변수는 그 사람의 환경이라 그대로 둔다.
"""
from __future__ import annotations

import os

import pytest

from backend import availability, model_refresh
from backend import env as nabla_env
from backend.executor.adapters.cli_common import clean_env

# conftest 의 autouse 봉인보다 먼저(수집 시점에) 잡아 둔 원래 이음매 — 몸통의 환경을 잰다
_ORIGINAL_LIST = model_refresh._run_list_command
_ORIGINAL_AUTH = availability._run_auth_probe


@pytest.fixture
def fresh_env(monkeypatch):
    """load_env 의 1회 가드와 이름 기록을 이 테스트 안에서만 새로 쓴다."""
    monkeypatch.setattr(nabla_env, "_loaded", False)
    monkeypatch.setattr(nabla_env, "_NABLA_NAMES", set())
    return nabla_env


def _own(monkeypatch, *names):
    """load_env 가 os.environ 에 직접 쓰는 이름도 테스트 끝에 치워지게 monkeypatch 에 등록한다."""
    for n in names:
        monkeypatch.setenv(n, "placeholder")
        monkeypatch.delenv(n)


def test_names_loaded_from_dotenv_and_the_db_url_are_stripped(tmp_path, monkeypatch, fresh_env):
    (tmp_path / ".env").write_text(
        "NABLA_AUDIT_MCP_TOKEN=tok-from-dotenv\n"
        "NABLA_DATABASE_URL=postgresql+psycopg://nabla:secret@127.0.0.1/nabla\n"
        "NABLA_AUDIT_VENDOR_API_KEY=sk-dotenv\n"
        "NABLA_AUDIT_SHELL_TOKEN=from-dotenv-but-shell-wins\n", encoding="utf-8")
    _own(monkeypatch, "NABLA_AUDIT_MCP_TOKEN", "NABLA_AUDIT_VENDOR_API_KEY")
    monkeypatch.setenv("NABLA_AUDIT_SHELL_TOKEN", "the-users-own")      # 셸이 먼저 — load_env 는 덮지 않는다
    monkeypatch.setenv("NABLA_DATABASE_URL", "")                          # conftest 봉인과 같은 모양
    fresh_env.load_env(tmp_path)
    env = clean_env()
    assert "NABLA_AUDIT_MCP_TOKEN" not in env          # .env 가 올린 비-API-키 비밀
    assert "NABLA_DATABASE_URL" not in env             # 누가 올렸든 언제나 빼는 이름
    assert "NABLA_AUDIT_VENDOR_API_KEY" not in env     # 종전 규칙
    assert env.get("NABLA_AUDIT_SHELL_TOKEN") == "the-users-own"   # 사용자의 셸 env 는 보존
    assert "PATH" in {k.upper() for k in env}


def test_names_saved_from_the_settings_screen_are_stripped(monkeypatch, fresh_env):
    """설정 화면(api_keys·credentials)이 os.environ 에 올린 이름 — MCP 토큰은 `*_API_KEY` 규칙에 안 걸린다."""
    from backend import api_keys, credentials

    _own(monkeypatch, "GITHUB_TOKEN", "NABLA_AUDIT_OTHER_TOKEN")
    monkeypatch.setattr(api_keys, "slots", lambda: [{"env": "GITHUB_TOKEN"}])
    monkeypatch.setattr(credentials, "edit_dotenv", lambda path, updates: list(updates))
    monkeypatch.setattr(credentials, "store_path", lambda store: __import__("pathlib").Path("unused"))
    api_keys.set_keys({"GITHUB_TOKEN": "ghp_example"})
    credentials.put(credentials.STORE_NABLA, "NABLA_AUDIT_OTHER_TOKEN", "value-1234567890")
    assert os.environ.get("GITHUB_TOKEN") == "ghp_example"          # 서버 자신은 쓴다
    env = clean_env()
    assert "GITHUB_TOKEN" not in env and "NABLA_AUDIT_OTHER_TOKEN" not in env


def test_probes_use_the_same_environment_as_the_adapters(monkeypatch, fresh_env):
    """인증 프로브(`agy models`)·목록 명령이 실행과 다른 환경을 보면 가용성이 실행과 어긋난다."""
    monkeypatch.setenv("NABLA_AUDIT_VENDOR_API_KEY", "sk-x")
    monkeypatch.setenv("NABLA_DATABASE_URL", "postgresql://u:p@h/db")
    fresh_env.mark_nabla("NABLA_AUDIT_MARKED")
    monkeypatch.setenv("NABLA_AUDIT_MARKED", "v")
    probe = availability._probe_env()
    assert probe["NO_COLOR"] == "1"
    for gone in ("NABLA_AUDIT_VENDOR_API_KEY", "NABLA_DATABASE_URL", "NABLA_AUDIT_MARKED"):
        assert gone not in probe


def _fake_run_sync(monkeypatch, seen: dict, stdout: str = "a\nb\n"):
    """세 이음매가 공유하는 `cli_common.run_sync` 를 가짜로 — 실 CLI 는 띄우지 않는다."""
    import subprocess

    from backend.executor.adapters import cli_common

    def fake(args, *, timeout, env=None, cwd=None):
        seen.update(args=list(args), timeout=timeout, env=env)
        return subprocess.CompletedProcess(list(args), 0, stdout, "")

    monkeypatch.setattr(cli_common, "run_sync", fake)


@pytest.mark.parametrize("seam", ["list", "auth"])
def test_the_subprocess_seams_pass_the_probe_environment(monkeypatch, fresh_env, seam):
    """conftest 가 봉인한 이음매가 아니라 원래 함수의 몸통을 잰다 — 임포트 시점에 잡아 둔 원본으로."""
    seen: dict = {}
    _fake_run_sync(monkeypatch, seen)
    monkeypatch.setenv("NABLA_DATABASE_URL", "postgresql://u:p@h/db")
    (_ORIGINAL_LIST if seam == "list" else _ORIGINAL_AUTH)(["agy", "models"])
    assert seen["args"] == ["agy", "models"]
    assert "NABLA_DATABASE_URL" not in seen["env"] and seen["env"]["NO_COLOR"] == "1"


def test_the_dsh_stack_dump_runs_with_the_clean_environment(monkeypatch, fresh_env, tmp_path):
    """`harness.plugin_stack` 의 `dsh --dump-default-config` 도 같은 길 — DB URL 을 dsh 에 넘기지 않는다."""
    from backend import harness

    seen: dict = {}
    _fake_run_sync(monkeypatch, seen, stdout="")
    monkeypatch.setattr(harness, "dsh_path", lambda: str(tmp_path / "dsh.exe"))
    monkeypatch.setattr(harness, "_STACK_CACHE", {})
    monkeypatch.setenv("NABLA_DATABASE_URL", "postgresql://u:p@h/db")
    val = harness.plugin_stack("audit-profile", refresh=True)
    assert seen["args"][1:] == ["--profile", "audit-profile", "--dump-default-config"]
    assert "NABLA_DATABASE_URL" not in seen["env"]
    assert val["available"] is False and val["plugins"] == []


@pytest.mark.parametrize("site", ["dsh-verify", "agy-usage"])
def test_the_remaining_direct_subprocess_sites_use_the_clean_environment(monkeypatch, fresh_env, tmp_path, site):
    """2차 감사 V2-A-8 — `dsh_presets.verify`·`usage._fetch_antigravity_quota` 가 env 를 안 줘 서버 환경 전체(DB URL)를
    벤더 CLI 에 실었다. 실 CLI 는 띄우지 않는다(`run_sync` 를 가짜로)."""
    import subprocess

    from backend import dsh_presets, usage
    from backend.executor.adapters import cli_common

    seen = {}

    def fake_run(argv, **kw):
        seen.update(argv=list(argv), env=kw.get("env"))
        return subprocess.CompletedProcess(argv, 0, '{"status": "SUCCESS"}', "")

    monkeypatch.setattr(cli_common, "run_sync", fake_run)
    monkeypatch.setenv("NABLA_DATABASE_URL", "postgresql://u:p@h/db")
    if site == "dsh-verify":
        monkeypatch.setattr(dsh_presets, "_dsh_exe", lambda: str(tmp_path / "dsh.exe"))
        dsh_presets.verify(tmp_path / "p.json", task="say ok", timeout=5)
    else:
        monkeypatch.setattr(usage.shutil, "which", lambda name, *a, **k: str(tmp_path / "agy.exe"))
        usage._fetch_antigravity_quota()
    assert seen["env"] is not None and "NABLA_DATABASE_URL" not in seen["env"]
    assert "PATH" in {k.upper() for k in seen["env"]}
