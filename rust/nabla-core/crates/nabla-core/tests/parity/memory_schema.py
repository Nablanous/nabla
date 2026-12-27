"""기억 저장소의 SQLite 꼴(`memory/memory.db`)을 레포의 Alembic 마이그레이션으로 지어 `src/memory_store/schema.sql` 로 옮겨 적는다.

레포 뿌리에서 레포의 가상 환경으로 돌린다:

    .venv/Scripts/python.exe rust/nabla-core/crates/nabla-core/tests/parity/memory_schema.py

빈 임시 데이터 뿌리에 `backend.memory.database` 의 로컬 엔진을 띄워 `upgrade head` 와 임베딩 표(`db.ensure_memory_vectors`)를 걸고,
`sqlite_master` 의 정의를 만든 순서대로 적는다. FTS5 의 그림자 표와 `sqlite_` 내부 표는 SQLite 가 스스로 만들므로 뺀다. 첫 줄의 판(revision)은
Rust 판이 새 파일에 찍는 `alembic_version` 이다 — 파이썬이 그 파일을 열면 이미 최신이라 마이그레이션을 다시 걸지 않는다.
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[5]
TARGET = HERE.parents[1] / "src" / "memory_store" / "schema.sql"
SHADOW = ("_data", "_idx", "_content", "_docsize", "_config")


def main() -> None:
    sys.path.insert(0, str(REPO))
    with tempfile.TemporaryDirectory() as scratch:
        os.environ["NABLA_ROOT"] = scratch
        from backend.memory import database

        eng = database._local_engine()
        path = database.local_path()
        eng.dispose()
        con = sqlite3.connect(path)
        try:
            head = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            virtual = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE sql LIKE 'CREATE VIRTUAL TABLE%'")]
            rows = con.execute("SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY rowid").fetchall()
        finally:
            con.close()
    shadows = {f"{v}{s}" for v in virtual for s in SHADOW}
    kept = [(kind, name, sql) for kind, name, sql in rows if not name.startswith("sqlite_") and name not in shadows]
    lines = [f"-- alembic head: {head}",
             "-- 이 파일은 tests/parity/memory_schema.py 가 레포의 마이그레이션으로 지은 SQLite 꼴이다. 손으로 고치지 않는다.", ""]
    for kind, name, sql in kept:
        lines.append(f"-- {kind} {name}")
        # SQLAlchemy 의 DDL 은 줄 끝에 공백을 남긴다(`, \n`) — 줄 끝 공백은 SQL 의 뜻이 없으므로 걷는다(`git diff --check` 가 깨끗하게)
        lines.append("\n".join(line.rstrip() for line in sql.strip().splitlines()) + ";")
        lines.append("")
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"head {head}: {len(kept)} statements -> {TARGET}")


if __name__ == "__main__":
    main()
