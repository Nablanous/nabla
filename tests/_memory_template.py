"""마이그레이션을 마친 빈 SQLite 기억 파일의 견본(D175 — 기본 저장소가 SQLite 다). 세션에 한 번 만들고 시험마다 복사해 쓴다 — 시험마다
Alembic 을 띄우지 않게. `tests/conftest.py` 의 봉인과 `tests/memory/conftest.py` 의 `memdb` 가 함께 쓴다."""
from __future__ import annotations

import shutil
import threading
from pathlib import Path
from typing import Any

_made: dict[str, Path] = {}
_lock = threading.Lock()


def memory_template(tmp_path_factory: Any) -> Path:
    with _lock:
        return _template(tmp_path_factory)


def _template(tmp_path_factory: Any) -> Path:
    if "p" not in _made:
        import sqlalchemy as sa

        from backend.memory import database

        path = tmp_path_factory.mktemp("memory-template") / database.FOLDER / database.FILE
        path.parent.mkdir(parents=True)
        url = f"sqlite:///{path.as_posix()}"
        eng = sa.create_engine(url)
        database.configure_sqlite(eng)                  # WAL 없이 — 파일 하나라 복사가 곧 사본이다
        database.migrate(eng, url)
        eng.dispose()
        _made["p"] = path
    return _made["p"]


def fresh_memory_db(tmp_path_factory: Any, folder: Path) -> Path:
    """`folder` 아래에 견본의 사본(`memory/memory.sqlite`)을 두고 그 자리를 돌려준다."""
    from backend.memory import database

    target = folder / database.FOLDER / database.FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(memory_template(tmp_path_factory), target)
    return target
