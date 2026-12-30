"""D897. 릴레이 본체와 파일, 연결, 일꾼을 공유하지 않는 신고 보관소."""

from __future__ import annotations

import hmac
import logging
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DAY = 86400
KEPT = 365 * DAY
ROOM = 512 * 1024 * 1024

_SCHEMA = """
CREATE TABLE IF NOT EXISTS installs (
    install TEXT PRIMARY KEY,
    key_hash BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    install TEXT NOT NULL REFERENCES installs ON DELETE CASCADE,
    user_id TEXT,
    received_at INTEGER NOT NULL,
    body TEXT NOT NULL,
    excerpt TEXT,
    state TEXT NOT NULL DEFAULT 'new' CHECK(state IN ('new', 'needs_person', 'planned', 'fixed', 'closed')),
    issue INTEGER,
    fixed_in TEXT,
    triage TEXT
);
CREATE INDEX IF NOT EXISTS reports_by_install ON reports(install, received_at);
CREATE INDEX IF NOT EXISTS reports_by_age ON reports(received_at);
CREATE INDEX IF NOT EXISTS excerpts_by_age ON reports(received_at) WHERE excerpt IS NOT NULL;
-- 먼저 받은 신고도 그대로 읽고, 지워질 때 판정까지 함께 지운다.
CREATE TABLE IF NOT EXISTS report_reviews (
    report_id TEXT PRIMARY KEY REFERENCES reports(id) ON DELETE CASCADE,
    review TEXT NOT NULL
);
-- 계정을 함께 보낸 사람의 메일. 카드가 보인 그 메일이고, 그 사람의 줄이 모두 없어지면 함께 없앤다.
CREATE TABLE IF NOT EXISTS accounts (
    user_id TEXT PRIMARY KEY,
    email TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS days (
    install TEXT NOT NULL REFERENCES installs ON DELETE CASCADE,
    day TEXT NOT NULL,
    user_id TEXT,
    received_at INTEGER NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (install, day)
);
CREATE INDEX IF NOT EXISTS days_by_age ON days(received_at);
-- 같은 날을 덮어쓴 횟수도 센다. 하루가 지나면 이 줄은 필요 없다.
CREATE TABLE IF NOT EXISTS day_writes (
    install TEXT NOT NULL REFERENCES installs ON DELETE CASCADE,
    at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS writes_by_install ON day_writes(install, at);
CREATE INDEX IF NOT EXISTS writes_by_age ON day_writes(at);
"""


class Refused(Exception):
    """요청에서 온 값은 담지 않는다."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _state(value: str) -> str:
    return "new" if value == "needs_person" else value


def _time(value: int) -> str:
    return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def forget_accounts(db: sqlite3.Connection) -> None:
    db.execute("""DELETE FROM accounts WHERE user_id NOT IN (SELECT user_id FROM reports WHERE user_id IS NOT NULL
                  UNION SELECT user_id FROM days WHERE user_id IS NOT NULL)""")


class InsightsStore:
    def __init__(self, folder: Path):
        self.folder = folder
        self.today = (-1, 0)  # 날과, 그날 처음 받을 때 쓰고 있던 크기
        self.told = -1
        path = folder / "insights.db"
        # SQLite 가 만드는 WAL 과 공유 메모리도 처음부터 같은 권한을 받는다.
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        path.chmod(0o600)
        db = self.db = sqlite3.connect(path, timeout=1)
        try:
            db.execute("PRAGMA auto_vacuum=INCREMENTAL")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(_SCHEMA)
        except Exception:
            db.close()
            raise

    def close(self) -> None:
        self.db.close()

    def _used(self) -> int:
        pages, = self.db.execute("PRAGMA page_count").fetchone()
        empty, = self.db.execute("PRAGMA freelist_count").fetchone()
        size, = self.db.execute("PRAGMA page_size").fetchone()
        return (pages - empty) * size

    def _room(self, now: int, signed_in: bool) -> None:
        used, today = self._used(), now // DAY
        if self.today[0] != today:
            self.today = (today, used)
        # 누가 일부러 채워도 그날만 닫힌다. 앱은 30일 동안 다시 보내므로 다른 사람의 신고를 잃지 않는다.
        # 로그인 없이 온 것은 하루 몫의 절반까지만 쓴다. 주소 몇 개로 로그인한 사람의 신고까지 막지 못한다.
        share = ROOM // 30 if signed_in else ROOM // 60
        if used >= ROOM or used - self.today[1] >= share or shutil.disk_usage(self.folder).free < ROOM:
            if self.told != today:
                self.told = today
                logging.getLogger(__name__).warning("The report store is full")
            raise Refused(503, "full")

    def _flush(self) -> None:
        # 지운 글이 WAL 의 앞쪽 프레임에 남을 수 있다. 읽는 쪽이 잡고 있으면 성공으로 답하지 않는다.
        busy, _, _ = self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if busy:
            raise Refused(503, "busy")

    def prune(self, now: int) -> None:
        # 오래 껐다 켜면 한꺼번에 기한이 지난다. WAL 이 본체만큼 커지지 않게 나눠 지운다.
        for statement, cutoff in (
            ("""UPDATE reports SET excerpt=NULL WHERE rowid IN
                (SELECT rowid FROM reports WHERE excerpt IS NOT NULL AND received_at<=? LIMIT 256)""", now - 30 * DAY),
            ("""DELETE FROM reports WHERE rowid IN
                (SELECT rowid FROM reports WHERE received_at<=? LIMIT 256)""", now - KEPT),
            ("""DELETE FROM days WHERE rowid IN
                (SELECT rowid FROM days WHERE received_at<=? LIMIT 256)""", now - KEPT),
        ):
            while True:
                with self.db as db:
                    changed = db.execute(statement, (cutoff,)).rowcount
                if changed < 256:
                    break
                self._flush()
        # 하루의 몫을 날마다 채우면 한 달에 다 찬다. 로그인 없이 보냈고 아무도 받아들이지 않은 것을 오래된 차례로 비운다.
        while self._used() > ROOM * 3 // 4:
            with self.db as db:
                gone = sum(db.execute(statement).rowcount for statement in (
                    """DELETE FROM reports WHERE rowid IN (SELECT rowid FROM reports WHERE user_id IS NULL
                       AND state IN ('new', 'closed') ORDER BY received_at LIMIT 256)""",
                    """DELETE FROM days WHERE rowid IN
                       (SELECT rowid FROM days WHERE user_id IS NULL ORDER BY received_at LIMIT 256)"""))
            self._flush()
            if not gone:
                break
        with self.db as db:
            db.execute("DELETE FROM day_writes WHERE at<=?", (now - DAY,))
            db.execute("""DELETE FROM installs WHERE NOT EXISTS (SELECT 1 FROM reports WHERE reports.install=installs.install)
                          AND NOT EXISTS (SELECT 1 FROM days WHERE days.install=installs.install)""")
            forget_accounts(db)
        self.db.execute("PRAGMA incremental_vacuum(64)").fetchall()
        self._flush()

    def _verify(self, install: str, digest: bytes) -> bool:
        known = self.db.execute("SELECT key_hash FROM installs WHERE install=?", (install,)).fetchone()
        if known and not hmac.compare_digest(known[0], digest):
            raise Refused(403, "wrong_install_key")
        return known is not None

    def mine(self, install: str, digest: bytes, delete: bool, now: int) -> dict:
        with self.db as db:
            db.execute("BEGIN IMMEDIATE" if delete else "BEGIN")
            self._verify(install, digest)
            if not delete:
                # 정리가 밀렸을 때도 기한이 지난 것은 보이지 않는다.
                kept = install, now - KEPT
                rows = db.execute("""SELECT id, state, fixed_in, received_at FROM reports
                                     WHERE install=? AND received_at>? ORDER BY received_at DESC, rowid DESC LIMIT 200""", kept)
                return {
                    "reports": [dict(id=i, state=_state(s), fixed_in=f, received_at=_time(t)) for i, s, f, t in rows],
                    "days": [d for d, in db.execute("SELECT day FROM days WHERE install=? AND received_at>? ORDER BY day DESC", kept)],
                }
            reports = db.execute("DELETE FROM reports WHERE install=?", (install,)).rowcount
            days = db.execute("DELETE FROM days WHERE install=?", (install,)).rowcount
            db.execute("DELETE FROM installs WHERE install=?", (install,))
            forget_accounts(db)
        self._flush()
        return {"reports": reports, "days": days}

    def save(self, install: str, digest: bytes, user_id: str | None, now: int, *,
             body: str, email: str = "", report_id: str | None = None, excerpt: str | None = None,
             day: str | None = None) -> tuple[dict, bool]:
        """응답과 이미 받은 신고인지 여부를 돌려준다."""
        with self.db as db:
            db.execute("BEGIN IMMEDIATE")
            known = self._verify(install, digest)
            if report_id is not None:
                row = db.execute("SELECT install, state FROM reports WHERE id=?", (report_id,)).fetchone()
                if row:
                    if row[0] != install:
                        raise Refused(409, "id_taken")
                    return {"id": report_id, "state": _state(row[1])}, True
                hour, total = db.execute("""SELECT count(*) FILTER (WHERE received_at>?), count(*) FROM reports
                                            WHERE install=? AND received_at>?""", (now - 3600, install, now - DAY)).fetchone()
                # 설치 번호를 바꿔 가며 보내도 계정의 하루는 하나다. 다른 사람의 신고를 거를 몫이 남는다.
                mine, = db.execute("SELECT count(*) FROM reports WHERE user_id=? AND received_at>?",
                                   (user_id, now - DAY)).fetchone()
                if hour >= 10 or max(total, mine) >= 30:
                    raise Refused(429, "rate_limited")
            else:
                count, = db.execute("SELECT count(*) FROM day_writes WHERE install=? AND at>?", (install, now - DAY)).fetchone()
                if count >= 4:
                    raise Refused(429, "rate_limited")

            self._room(now, user_id is not None)
            if not known:
                db.execute("INSERT INTO installs VALUES (?, ?)", (install, digest))
            if user_id and email:
                db.execute("""INSERT INTO accounts VALUES (?, ?)
                              ON CONFLICT(user_id) DO UPDATE SET email=excluded.email""", (user_id, email))
            if report_id is not None:
                db.execute("""INSERT INTO reports(id, install, user_id, received_at, body, excerpt)
                              VALUES (?, ?, ?, ?, ?, ?)""", (report_id, install, user_id, now, body, excerpt))
                return {"id": report_id, "state": "new"}, False
            db.execute("INSERT INTO day_writes VALUES (?, ?)", (install, now))
            db.execute("""INSERT INTO days(install, day, user_id, received_at, body) VALUES (?, ?, ?, ?, ?)
                          ON CONFLICT(install, day) DO UPDATE SET user_id=excluded.user_id,
                          received_at=excluded.received_at, body=excluded.body""", (install, day, user_id, now, body))
            # 계정 없이 보낸 요약이 그 계정의 마지막 줄을 덮었을 수 있다.
            forget_accounts(db)
        self._flush()
        return {"day": day}, False
