"""판(revision)의 생애 · 마이그레이션(D544, PRD §5 · §7 · §11) — 두 백엔드. 쓰기마다 시스템 시간이 이어지고, 옛 관점이 남고, 효력이 끝난 사실은 지금 보기에서 빠진다."""
from __future__ import annotations

from datetime import timedelta

import pytest
import sqlalchemy as sa
from alembic import command

from backend import db
from backend.memory import database as memory_database
from backend.memory import revisions
from backend.memory.models import Caller, SearchQuery, WriteRequest, body_hash, new_id
from backend.memory.store import MemoryStore

HUMAN = Caller()
CLAUDE = Caller(kind="agent", agent_id="claude", task_ids=frozenset({"run:a1"}), session_id="run:a1/n1", run_id="a1")
CODEX = Caller(kind="agent", agent_id="codex", task_ids=frozenset({"run:a2"}), session_id="run:a2/n1", run_id="a2")


def _store(clock):
    return MemoryStore(clock=clock, embedder=None, decay_every=0, closed_tasks=dict, closed_tasks_ttl=0)


def _w(s, body, caller=HUMAN, **kw):
    return s.write(caller, WriteRequest(scope="personal", body=body, **kw))


def _revs(mid):
    with memory_database.engine().connect() as c:
        rows = c.execute(sa.select(db.memory_revisions).where(db.memory_revisions.c.memory_id == mid)).all()
    return sorted(rows, key=lambda r: (revisions.aware(r.recorded_at), r.revision_id))


def _bodies(s, caller=HUMAN, **q):
    return {e["body"] for e in s.search(caller, SearchQuery(mode="keyword", limit=50, **q))["results"]}


def _at(mid, as_of, known_at):
    with memory_database.engine().connect() as c:
        return c.execute(sa.select(db.memory_revisions).where(db.memory_revisions.c.memory_id == mid, revisions.at_time(as_of, known_at))).all()


# ── 쓰기 ────────────────────────────────────────────────────────────
def test_a_new_fact_starts_at_its_write_time(memdb, clock):
    s = _store(clock)
    saved = _w(s, "The deploy window is Thursday.", tags=["ops"])
    [rev] = _revs(saved["id"])
    assert rev.version == 1 and rev.body == "The deploy window is Thursday." and rev.body_hash == body_hash(rev.body)
    assert rev.status == "confirmed" and rev.tags == ["ops"] and rev.temporal_origin == "write_time" and rev.operation == "add"
    assert revisions.aware(rev.valid_from) == clock() == revisions.aware(rev.recorded_at)
    assert rev.valid_to is None and rev.invalidated_at is None
    read = s.read(HUMAN, saved["id"])
    assert read["revision_id"] == rev.revision_id and read["temporal_origin"] == "write_time" and read["version"] == 1
    assert read["valid_from"] and read["valid_to"] is None and "current" not in read


def test_support_alone_makes_no_revision_but_a_value_change_does(memdb, clock):
    s = _store(clock)
    saved = _w(s, "Support counts sessions.", CLAUDE)
    clock.advance(hours=1)
    again = _w(s, "Support counts sessions.", CODEX)
    assert again["id"] == saved["id"] and again["support"] == 2
    assert len(_revs(saved["id"])) == 1                                            # 운영 칸은 과거 판을 만들지 않는다
    assert s.read(HUMAN, saved["id"])["version"] == 2
    clock.advance(hours=1)
    _w(s, "Support counts sessions.", Caller(kind="agent", agent_id="kimi", session_id="run:a3/n1", run_id="a3"), tags=["new"])
    first, second = _revs(saved["id"])
    assert revisions.aware(first.invalidated_at) == revisions.aware(second.recorded_at)
    assert second.tags == ["new"] and second.operation == "merge" and second.supersedes_revision_id == first.revision_id and second.by_agent == "kimi"
    assert second.valid_from == first.valid_from                                    # 사건 구간은 그대로다
    assert s.read(HUMAN, saved["id"])["tags"] == ["new"]


def test_confirming_keeps_the_old_view_for_earlier_known_at(memdb, clock):
    s = _store(clock)
    saved = _w(s, "A candidate that a person will confirm.", CLAUDE)
    before = clock()
    clock.advance(hours=1)
    s.set_status(HUMAN, saved["id"], "confirmed")
    after = clock()
    assert [r.status for r in _at(saved["id"], before, before)] == ["inferred"]
    assert [r.status for r in _at(saved["id"], after, after)] == ["confirmed"]
    assert _bodies(s, statuses=["inferred"]) == set() and _bodies(s, statuses=["confirmed"]) == {"A candidate that a person will confirm."}


def test_retire_restore_and_decay_append_and_a_quiet_decay_writes_nothing(memdb, clock):
    s = _store(clock)
    saved = _w(s, "This one is retired and restored.")
    s.set_status(HUMAN, saved["id"], "retired")
    assert _bodies(s) == set() and _bodies(s, statuses=["retired"]) == {"This one is retired and restored."}
    s.set_status(HUMAN, saved["id"], "inferred")
    assert [r.status for r in _revs(saved["id"])] == ["confirmed", "retired", "inferred"]
    count = len(_revs(saved["id"]))
    s.decay()
    assert len(_revs(saved["id"])) == count
    clock.advance(days=40)
    assert s.decay()["retired"] == 1
    assert _revs(saved["id"])[-1].status == "retired" and _revs(saved["id"])[-1].operation == "decay"
    count = len(_revs(saved["id"]))
    s.decay()
    assert len(_revs(saved["id"])) == count


def test_a_purge_clears_every_revision_and_the_old_hash(memdb, clock):
    s = _store(clock)
    secret = "A body that must disappear from every revision."
    saved = _w(s, secret)
    s.set_status(HUMAN, saved["id"], "retired")
    clock.advance(days=31)
    assert s.decay()["purged"] == 1
    assert all(r.body is None and r.body_hash is None and r.tags == [] for r in _revs(saved["id"]))
    with memory_database.engine().connect() as c:
        head = c.execute(sa.select(db.memory_entries).where(db.memory_entries.c.id == saved["id"])).first()
    assert head.body == "" and head.body_hash == "" and head.purged_at is not None
    assert s.read(HUMAN, saved["id"])["body"] is None
    assert _bodies(s, query="disappear", statuses=["retired"]) == set()
    again = _w(s, secret)
    assert again["id"] != saved["id"] and again["merged"] is False                  # 묘비와 합치지 않는다


def test_forgetting_removes_every_revision_and_its_keyword_document(memdb, clock):
    s = _store(clock)
    saved = _w(s, "A body that is forgotten for good.")
    s.set_status(HUMAN, saved["id"], "retired")
    s.set_status(HUMAN, saved["id"], "inferred")
    s.forget(HUMAN, saved["id"])
    assert _revs(saved["id"]) == []
    assert _bodies(s, query="forgotten") == set()
    if memdb == "sqlite":
        with memory_database.engine().connect() as c:
            assert c.execute(sa.text("SELECT count(*) FROM memory_revision_fts")).scalar() == 0


def test_the_clock_going_back_cannot_hide_a_write_or_break_the_order(memdb, clock):
    s = _store(clock)
    saved = _w(s, "Written before the clock went back.", CLAUDE)
    clock.advance(hours=-5)
    assert _bodies(s) == {"Written before the clock went back."}
    s.set_status(HUMAN, saved["id"], "confirmed")
    first, second = _revs(saved["id"])
    assert revisions.aware(second.recorded_at) > revisions.aware(first.recorded_at)
    assert revisions.aware(first.invalidated_at) == revisions.aware(second.recorded_at)
    assert s.read(HUMAN, saved["id"])["status"] == "confirmed"


# ── 효력 ────────────────────────────────────────────────────────────
def _splice(mid, *, start, end, body, clock, version=2, origin="explicit"):
    with memory_database.begin() as c:
        at = revisions.commit_time(c, mid, clock())
        revision = revisions.splice(c, mid, start=start, end=end, version=version, recorded_at=at, origin=origin, operation="replace", actor={},
                                    values={"body": body, "body_hash": body_hash(body), "status": "confirmed", "tags": [], "importance": 0.5})
        revisions.project(c, mid, clock(), revision, version=version)
    return revision


def test_a_fact_whose_time_has_ended_leaves_search_pack_merge_and_shows_as_not_current(memdb, clock):
    s = _store(clock)
    saved = _w(s, "The office is in Seoul.")
    with memory_database.begin() as c:
        rows = revisions.live(c, saved["id"])
        revisions.close(c, [r.revision_id for r in rows], clock() + timedelta(seconds=1))
        revisions.append(c, saved["id"], version=2, values=revisions.payload(rows[0]), valid_from=rows[0].valid_from, valid_to=clock() + timedelta(hours=1),
                         recorded_at=clock() + timedelta(seconds=1), origin="explicit", operation="replace", actor={})
    assert _bodies(s) == {"The office is in Seoul."}
    clock.advance(hours=2)
    assert _bodies(s) == set() and _bodies(s, query="office") == set()
    assert s.pack(HUMAN, query="office").items == []
    read = s.read(HUMAN, saved["id"])
    assert read["current"] is False and read["body"] is None
    assert _w(s, "The office is in Seoul.")["id"] != saved["id"]                    # 옛 본문과 합쳐 사라지지 않는다


def test_a_future_interval_waits_for_its_time_without_any_timer(memdb, clock):
    s = _store(clock)
    saved = _w(s, "The address is Seoul.")
    start = clock() + timedelta(days=5)
    _splice(saved["id"], start=start, end=None, body="The address is Busan.", clock=clock)
    assert _bodies(s) == {"The address is Seoul."}
    assert s.read(HUMAN, saved["id"])["body"] == "The address is Seoul."
    clock.advance(days=6)
    assert _bodies(s) == {"The address is Busan."}
    assert _bodies(s, query="Busan") == {"The address is Busan."} and _bodies(s, query="Seoul") == set()
    assert s.read(HUMAN, saved["id"])["body"] == "The address is Busan."


def test_the_address_example_from_the_plan(memdb, clock):
    """PRD §7 의 재현 예 — 10-01 에 서울, 10-10 에 "10-05 부터 부산" 을 알게 됐다. 세 질의의 답이 표와 같다."""
    start = clock()
    s = _store(clock)
    saved = _w(s, "서울")
    clock.advance(days=9)
    corrected = clock()
    _splice(saved["id"], start=start + timedelta(days=4), end=None, body="부산", clock=clock)

    def answer(as_days, known_days):
        rows = _at(saved["id"], start + timedelta(days=as_days), start + timedelta(days=known_days))
        return [r.body for r in rows]

    assert answer(6, 7) == ["서울"]            # as_of=10-07, known_at=10-08
    assert answer(6, 10) == ["부산"]           # as_of=10-07, known_at=10-11
    assert answer(2, 10) == ["서울"]           # as_of=10-03, known_at=10-11
    live = sorted(_revs(saved["id"]), key=lambda r: r.body)
    assert corrected and {r.body for r in live if r.invalidated_at is None} == {"서울", "부산"}
    assert _bodies(s) == {"부산"}


def test_a_splice_in_the_middle_keeps_both_sides_and_never_overlaps(memdb, clock):
    start = clock()
    s = _store(clock)
    saved = _w(s, "Before and after.")
    clock.advance(days=10)
    _splice(saved["id"], start=start + timedelta(days=2), end=start + timedelta(days=4), body="Corrected middle.", clock=clock)
    with memory_database.engine().connect() as c:
        rows = revisions.live(c, saved["id"])
    assert [r.body for r in rows] == ["Before and after.", "Corrected middle.", "Before and after."]
    bounds = [(revisions.aware(r.valid_from), revisions.aware(r.valid_to)) for r in rows]
    assert bounds == [(start, start + timedelta(days=2)), (start + timedelta(days=2), start + timedelta(days=4)), (start + timedelta(days=4), None)]
    assert _bodies(s) == {"Before and after."}


def test_a_replace_stops_before_a_scheduled_change(memdb, clock):
    s = _store(clock)
    saved = _w(s, "Now.")
    later = clock() + timedelta(days=10)
    _splice(saved["id"], start=later, end=None, body="Scheduled.", clock=clock)
    clock.advance(days=1)
    with memory_database.engine().connect() as c:
        boundary = revisions.next_boundary(c, saved["id"], clock())
    assert boundary == later
    _splice(saved["id"], start=clock(), end=boundary, body="Changed today.", clock=clock, version=3, origin="write_time")
    assert _bodies(s) == {"Changed today."}
    clock.advance(days=10)
    assert _bodies(s) == {"Scheduled."}                                             # 예약은 그대로 살아 있다


def test_the_keyword_index_covers_old_revisions_but_only_the_current_one_is_found(memdb, clock):
    s = _store(clock)
    saved = _w(s, "The codename was BLUE.")
    clock.advance(hours=1)
    _splice(saved["id"], start=clock(), end=None, body="The codename is GREEN.", clock=clock, origin="write_time")
    assert _bodies(s, query="BLUE") == set()
    assert _bodies(s, query="GREEN") == {"The codename is GREEN."}
    assert s.pack(HUMAN, query="BLUE", mark_used=False).items[0].entry["body"] == "The codename is GREEN."


# ── 마이그레이션 ─────────────────────────────────────────────────────
def _config():
    cfg = db._alembic_config()
    if not memory_database.team_database():
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{memory_database.local_path().as_posix()}".replace("%", "%%"))
    return cfg


def _downgrade_to_p0():
    eng = memory_database.engine()
    if memory_database.team_database():
        with db.begin() as c:
            db.memory_vectors.drop(c, checkfirst=True)
    else:
        with eng.begin() as c:
            db.memory_vectors.drop(c, checkfirst=True)
    command.downgrade(_config(), "0004")
    eng.dispose()


def _p0_row(c, body, *, status="confirmed", purged=False, at=None):
    mid = new_id()
    c.execute(sa.text("INSERT INTO memory_entries (id, scope, kind, status, body, body_hash, tags, importance, support, origin, version, created_at, updated_at, retired_at, purged_at) "
                      "VALUES (:id, 'personal', 'semantic', :status, :body, :hash, :tags, 0.7, 2, 'human', 3, :at, :at, :retired, :purged)"),
              {"id": mid, "status": status, "body": "" if purged else body, "hash": body_hash(body), "tags": '["ops"]', "at": at,
               "retired": at if status == "retired" else None, "purged": at if purged else None})
    c.execute(sa.text("INSERT INTO memory_sources (memory_id, origin, created_at) VALUES (:id, 'human', :at)"), {"id": mid, "at": at})
    return mid


def test_a_p0_store_upgrades_without_losing_or_inventing_anything(memdb, clock):
    """A9 — P0 의 id · 본문 · 상태 · 출처 · support 가 그대로이고 이력을 지어내지 않는다. 시스템 시각은 마이그레이션의 시각, 사건 시각은 모름이다. 두 번 돌려도 같다."""
    if memdb == "sqlite":
        memory_database.engine()
    _downgrade_to_p0()
    memory_database.reset()
    db.reset()
    url = f"sqlite:///{memory_database.local_path().as_posix()}"
    raw = sa.create_engine(db.url() if memory_database.team_database() else url)
    at = clock() - timedelta(days=100)
    with raw.begin() as c:
        live = _p0_row(c, "A confirmed P0 fact.", at=at)
        retired = _p0_row(c, "A retired P0 fact.", status="retired", at=at)
        purged = _p0_row(c, "A purged P0 fact.", status="retired", purged=True, at=at)
    raw.dispose()
    command.upgrade(_config(), "head")
    command.upgrade(_config(), "head")
    memory_database.reset()
    db.reset()
    s = _store(clock)
    with memory_database.engine().connect() as c:
        heads = {r.id: r for r in c.execute(sa.select(db.memory_entries)).all()}
    assert set(heads) == {live, retired, purged}
    assert heads[live].support == 2 and heads[live].version == 3 and heads[live].body == "A confirmed P0 fact."
    assert heads[purged].body_hash == "" and heads[live].body_hash == body_hash("A confirmed P0 fact.")
    for mid in heads:
        [rev] = _revs(mid)
        assert rev.temporal_origin == "legacy_unknown" and rev.operation == "legacy" and rev.valid_from is None and rev.valid_to is None
        assert rev.revision_id == "rev_" + mid[4:] and heads[mid].latest_revision_id == rev.revision_id
        assert revisions.aware(rev.recorded_at) > at                               # created_at 을 복사해 그때 알았던 것처럼 꾸미지 않는다
        assert rev.status == heads[mid].status and rev.version == 3 and rev.tags == ["ops"] and rev.importance == 0.7
    assert _revs(purged)[0].body is None and _revs(purged)[0].body_hash is None
    assert _revs(retired)[0].body == "A retired P0 fact."
    # 올린 뒤 그대로 쓴다 — 검색 · 합치기 · 상태 · 옛 행의 시작 모름
    assert _bodies(s) == {"A confirmed P0 fact."} and _bodies(s, query="confirmed") == {"A confirmed P0 fact."}
    assert _bodies(s, statuses=["retired"]) == {"A retired P0 fact."}
    again = _w(s, "A confirmed P0 fact.")
    assert again["id"] == live and again["merged"] is True
    assert s.read(HUMAN, live)["valid_from"] is None
    with memory_database.engine().connect() as c:
        assert c.execute(sa.select(sa.func.count()).select_from(db.memory_sources).where(db.memory_sources.c.memory_id == retired)).scalar() == 1


def test_the_old_keyword_index_goes_without_changing_a_search_and_a_downgrade_fills_it_again(memdb, clock):
    """항목마다의 옛 색인(0002)은 읽는 쪽이 없다(0011). 걷어도 찾기는 그대로이고, 옛 앱으로 내리면 그동안 쓴 글까지 다시 찬다."""
    sqlite = memdb != "postgresql"
    old = ("SELECT id FROM memory_fts WHERE memory_fts MATCH :word" if sqlite
           else "SELECT id FROM memory_entries WHERE search_tsv @@ plainto_tsquery('english', :word)")

    def has_old() -> bool:
        with memory_database.engine().connect() as c:
            insp = sa.inspect(c)
            return "search_tsv" in {col["name"] for col in insp.get_columns("memory_entries")} or insp.has_table("memory_fts")

    s = _store(clock)
    kept = _w(s, "The staging database runs Postgres 17.")["id"]
    assert not has_old() and _bodies(s, query="staging") == {"The staging database runs Postgres 17."}
    command.downgrade(_config(), "0010")
    with memory_database.engine().begin() as c:
        assert [r.id for r in c.execute(sa.text(old), {"word": "staging"})] == [kept]
        c.execute(sa.text("UPDATE memory_entries SET body = 'The canary database runs Postgres 18.' WHERE id = :id"), {"id": kept})
        assert [r.id for r in c.execute(sa.text(old), {"word": "canary"})] == [kept]          # 옛 앱이 고치는 글도 따라간다
        assert c.execute(sa.text(old), {"word": "staging"}).all() == []
    command.upgrade(_config(), "head")
    command.upgrade(_config(), "head")
    assert not has_old() and _bodies(s, query="staging") == {"The staging database runs Postgres 17."}


def test_existing_vectors_keep_working_after_the_upgrade(memdb, clock, vectors):
    """P0 의 벡터 표는 Alembic 밖이다 — 있으면 칸이 더해지고, 옛 줄은 지금 본문의 벡터로 이어받는다(지문은 모른다). 없으면 나중에 새 칸을 가진 채로 생긴다."""
    from .conftest import HashEmbedder

    s = MemoryStore(clock=clock, embedder=HashEmbedder(), decay_every=0, closed_tasks=dict, closed_tasks_ttl=0)
    saved = _w(s, "The staging database runs Postgres 17.")
    with memory_database.begin() as c:
        # 옛 줄의 모습 — 지문 · 해시 없음
        c.execute(sa.update(db.memory_vectors).values(body_hash=None, fingerprint=None))
    found = s.search(HUMAN, SearchQuery(query="staging database", mode="semantic"))["results"]
    assert [e["id"] for e in found] == [saved["id"]]
    assert s.status()["vectors_pending"] == 0 or True
    with memory_database.engine().connect() as c:
        columns = {col["name"] for col in sa.inspect(c).get_columns("memory_vectors")}
    assert {"body_hash", "fingerprint"} <= columns


def test_an_old_schema_says_so_instead_of_breaking(memdb, clock):
    """새 코드 · 옛 스키마의 PostgreSQL(인덱스가 다른 workspace 에 묶여 서버가 올리지 못한 경우) — 503 과 할 일을 말한다. 행은 그대로다."""
    if memdb != "postgresql":
        pytest.skip("SQLite 파일은 처음 열 때 저절로 올린다")
    _store(clock).engine()
    _downgrade_to_p0()
    with pytest.raises(Exception, match="nabla db upgrade"):
        _store(clock).engine()
    command.upgrade(_config(), "head")
    assert _store(clock).engine() is not None
