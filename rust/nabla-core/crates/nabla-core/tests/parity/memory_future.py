"""파이썬 저장소가 예약한 미래 판을 Rust 시험의 씨앗으로 적는다(`memory_future.json`).

레포 뿌리에서 레포의 가상 환경으로 돌린다:

    .venv/Scripts/python.exe rust/nabla-core/crates/nabla-core/tests/parity/memory_future.py

빈 임시 데이터 뿌리에서 temporal 계층을 켜고 고정 시계로 `backend.memory.store.MemoryStore` 를 돌린다. 항목 둘을 짓는다.

- `scheduled` — T0 에 사람이 쓰고, 같은 때 T0+10일부터의 교체를 예약한다(`tests/memory/test_db_memory_temporal.py` 의
  `test_a_scheduled_change_waits_and_a_plain_replace_keeps_it` 의 앞 절반). Rust 시험이 그 사이에 날짜 없는 교체를 하고 예약이 남는지 잰다.
- `later` — T0+7일부터 맞는 사실을 T0 에 적는다. 그때까지는 지금 유효한 판이 없다.

id 는 고정 수열로 지어(`uuid.uuid4` 를 바꿔 끼운다) 다시 돌려도 같은 파일이 나온다. 파이썬이 적은 세 표(항목 · 판 · 출처)의 행을 그대로 옮긴다.
"""
from __future__ import annotations

import itertools
import json
import os
import sqlite3
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[5]
TARGET = HERE / "memory_future.json"
T0 = datetime(2026, 10, 12, 9, 0, tzinfo=timezone.utc)
TABLES = ("memory_entries", "memory_revisions", "memory_sources")


class Clock:
    def __init__(self, at: datetime) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at


def main() -> None:
    sys.path.insert(0, str(REPO))
    counter = itertools.count(1)
    uuid.uuid4 = lambda: uuid.UUID(int=next(counter))
    with tempfile.TemporaryDirectory() as scratch:
        os.environ["NABLA_ROOT"] = scratch
        from backend.memory import database
        from backend.memory import settings as memory_settings
        from backend.memory.models import Caller, write_request
        from backend.memory.store import MemoryStore

        memory_settings.save({"temporal": True})
        store = MemoryStore(clock=Clock(T0), embedder=None, decay_every=0, closed_tasks=dict, closed_tasks_ttl=0)
        person = Caller()
        saved = store.write(person, write_request({"body": "On call is Ada."}))
        scheduled_from = T0 + timedelta(days=10)
        scheduled = store.write(person, write_request({"operation": "replace", "id": saved["id"], "expected_version": 1, "body": "On call is Bob.",
                                                       "temporal_mode": "explicit", "valid_from": scheduled_from.isoformat()}))
        later_from = T0 + timedelta(days=7)
        later = store.write(person, write_request({"body": "The new office opens next week.", "valid_from": later_from.isoformat()}))
        path = database.local_path()
        store.engine().dispose()
        database.reset()
        con = sqlite3.connect(path)
        con.row_factory = sqlite3.Row
        try:
            tables = {t: [dict(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in TABLES}
        finally:
            con.close()
    doc = {
        "t0": T0.isoformat(),
        "scheduled": {"id": saved["id"], "version": scheduled["version"], "valid_from": scheduled_from.isoformat()},
        "later": {"id": later["id"], "valid_from": later_from.isoformat()},
        "tables": tables,
    }
    TARGET.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{sum(len(rows) for rows in tables.values())} rows -> {TARGET}")


if __name__ == "__main__":
    main()
