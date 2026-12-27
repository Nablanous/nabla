"""데스크톱 셸과 serve 가 올린 `NABLA_*` 는 자식 환경에서 벗긴다(D146) — 사용자가 둔 변수는 그대로다.

설치본 뿌리(`NABLA_ROOT`)와 CLI 홈이 에이전트의 셸 pane 으로 새면, 그 터미널에서 돌린 개발 체크아웃의 pytest 와 `nabla` 가
설치본 데이터와 자격증명 사본을 본다. 그래서 셸이 넘긴 이름(`--nabla-names`)과 serve 가 스스로 올린 이름을 `env.mark_nabla` 로
표시한다. 이름만 보는 새 차단 집합은 두지 않는다 — `clean_env` 를 바꾸면 상주에도 걸린다.
"""
from __future__ import annotations

import os

import pytest

from backend import env as nabla_env, serve
from backend.executor.adapters.cli_common import clean_env

# 셸(desktop/src/main.js)이 싣는 이름 — 셸은 키에서 목록을 만든다. `NABLA_PATH_REFRESH` 는 저장된 PATH 다시 읽기의 스위치(S19)
SHELL_NAMES = ["NABLA_ROOT", "NABLA_CLI_HOME", "NABLA_UI_DIST", "NABLA_DEV_ORIGINS", "NABLA_USAGE_POLL",
               "NABLA_MOCK", "NABLA_MOCK_DELAY", "NABLA_PATH_REFRESH"]


@pytest.fixture
def published(monkeypatch, tmp_path):
    """셸이 넘긴 env 를 심고 serve 의 `publish_env` 를 부른다. serve 가 `os.environ` 에 직접 쓰는 이름도 끝에 되돌린다."""
    monkeypatch.setattr(nabla_env, "_NABLA_NAMES", set())
    for name in SHELL_NAMES:
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    for name in serve.OWN_NAMES:
        monkeypatch.setenv(name, "placeholder")
        monkeypatch.delenv(name)
    monkeypatch.setenv("NABLA_ALLOWED_ORIGINS", "http://dev-box:5173")
    serve.publish_env(47218, "inst-x", SHELL_NAMES)
    return tmp_path


def test_shell_and_serve_names_are_stripped(published):
    assert os.environ["NABLA_ALLOWED_ORIGINS"] == "http://127.0.0.1:47218,http://localhost:47218,http://dev-box:5173"
    assert os.environ["NABLA_API_BASE"] == "http://127.0.0.1:47218" and os.environ["NABLA_INSTANCE_ID"] == "inst-x"
    env = clean_env()
    leaked = [n for n in (*SHELL_NAMES, *serve.OWN_NAMES) if n in env]
    assert leaked == []


def test_user_set_node_options_and_codex_home_survive(published, monkeypatch):
    """사용자의 하네스 변수는 그 사람의 환경이다(상속 모드 D111 · clean_env D117)."""
    monkeypatch.setenv("NODE_OPTIONS", "--max-old-space-size=4096")
    monkeypatch.setenv("CODEX_HOME", str(published / "codex"))
    env = clean_env()
    assert env["NODE_OPTIONS"] == "--max-old-space-size=4096" and env["CODEX_HOME"] == str(published / "codex")


def test_unlisted_python_names_are_untouched(published, monkeypatch):
    """셸은 `PYTHON*` 을 더하지도 표시하지도 않는다 — 사용자가 둔 것은 자식(사용자의 파이썬 도구)에게 그대로 간다."""
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")
    monkeypatch.setenv("PYTHONUTF8", "1")
    env = clean_env()
    assert env["PYTHONIOENCODING"] == "utf-8" and env["PYTHONUTF8"] == "1"
