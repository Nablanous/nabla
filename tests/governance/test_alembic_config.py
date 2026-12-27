"""Alembic 설정이 서버 프로세스를 해치지 않는다 — 로거 소등(S-5)과 로캘 인코딩(T-1).

두 사고가 같은 파일(`alembic.ini`·`migrations/env.py`)에서 났다.

- `env.py` 의 `fileConfig(...)` 기본값 `disable_existing_loggers=True` 가 서버 기동 때(`db.startup` → `upgrade`)
  uvicorn·nabla 로거를 전부 껐다. 상주 백엔드는 9일 동안 접근 로그·500 traceback 을 한 줄도 남기지 않았다.
- Alembic 은 `alembic.ini` 를 `encoding="locale"` 로 읽는다. 첫 줄의 한글 주석이 cp1252 러너(GitHub windows)에서
  `UnicodeDecodeError` 를 냈다 — main CI windows 가 12일 동안 빨강이었다.
"""
from __future__ import annotations

import logging

from backend import db

from _paths import REPO_ROOT


def test_alembic_ini_is_ascii():
    raw = (REPO_ROOT / "alembic.ini").read_bytes()
    bad = [i for i, b in enumerate(raw) if b > 0x7F]
    assert not bad, (
        "alembic.ini 에 ASCII 밖 바이트가 있다(첫 위치 %d) — Alembic 이 로캘 인코딩으로 읽어 "
        "cp1252 러너에서 죽는다. 주석을 ASCII 로 쓰거나 지워라." % bad[0])


def test_programmatic_upgrade_keeps_existing_loggers(tmp_path, monkeypatch):
    names = ("uvicorn.error", "uvicorn.access", "nabla.db", "nabla.storage")
    loggers = [logging.getLogger(n) for n in names]
    for lg in loggers:
        lg.disabled = False
    monkeypatch.setenv(db.ENV_URL, f"sqlite:///{(tmp_path / 'log.db').as_posix()}")
    db.reset()
    try:
        assert db.upgrade() == db.head_revision()
    finally:
        db.reset()
    off = [lg.name for lg in loggers if lg.disabled]
    assert not off, f"마이그레이션이 로거를 껐다 — 서버 로그가 사라진다: {off}"


def test_cli_path_does_not_disable_loggers_either():
    """alembic CLI 로 직접 돌 때(로깅 설정을 하는 갈래)도 기존 로거는 끄지 않는다 — 소스로 확인한다.

    이 갈래를 테스트 프로세스에서 실제로 돌리면 루트 로거 핸들러가 갈아끼워져 이후 테스트의 로그 캡처가 흔들린다.
    """
    src = (REPO_ROOT / "migrations" / "env.py").read_text(encoding="utf-8")
    assert "disable_existing_loggers=False" in src
    assert 'attributes.get("configure_logger", True)' in src
