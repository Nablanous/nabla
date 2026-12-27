"""기억의 작업 큐 · 전송 원장 · 예산(D544, PRD §5.2 · §10) — 두 백엔드.

**기본 설치는 아무것도 돌지 않는다**(HTTP 0 · 작업 0). 켠 설치에서 원문은 먼저 커밋되고, 호출 전에 원장이 커밋되며, 결과의 뜻을 뭉개지 않는다 — 제공자 실패는 "끝남" 이 아니고, lease 를 잃은 호출의 결과는 버린다.
"""
from __future__ import annotations

import threading
from datetime import timedelta

import pytest
import sqlalchemy as sa

from backend import db
from backend.memory import budget, embeddings, jobs
from backend.memory import database as memory_database
from backend.memory import settings as memory_settings
from backend.memory.models import Caller, MemoryDenied, MemoryInvalid, MemoryNotFound, SearchQuery, SemanticUnavailable, WriteRequest
from backend.memory.store import MemoryStore

from .conftest import HashEmbedder

HUMAN = Caller()
CLAUDE = Caller(kind="agent", agent_id="claude", task_ids=frozenset({"run:a1"}), session_id="run:a1/n1", run_id="a1")


def _store(clock, embedder=None):
    return MemoryStore(clock=clock, embedder=embedder, decay_every=0, closed_tasks=dict, closed_tasks_ttl=0)


def _w(store, body, caller=HUMAN, scope="personal", **kw):
    return store.write(caller, WriteRequest(scope=scope, body=body, **kw))


def _rows(table):
    with memory_database.engine().connect() as c:
        return c.execute(sa.select(table)).all()


def _job(mid):
    rows = [r for r in _rows(db.memory_jobs) if r.memory_id == mid]
    assert len(rows) == 1, rows
    return rows[0]


def _vectors():
    return _rows(db.memory_vectors) if sa.inspect(memory_database.engine()).has_table("memory_vectors") else []


def _attempts(job_id):
    return sorted((r for r in _rows(db.memory_job_attempts) if r.job_id == job_id), key=lambda r: r.attempt_no)


class Down(HashEmbedder):
    def embed(self, texts):
        self.calls += 1
        raise RuntimeError("endpoint down")


# ── 기본 설치 ───────────────────────────────────────────────────────
def test_the_default_install_makes_no_jobs_and_calls_nothing(memdb, clock, monkeypatch):
    """A1 — 제공자를 고르지 않은 설치. 작업 0 · 호출 0 · 원장 0."""
    s = _store(clock)
    _w(s, "Nothing is sent anywhere.")
    assert s.backfill()["embedded"] == 0
    assert jobs.run_once(s, limit=8) == {"embedded": 0, "failed": 0, "claimed": 0}
    assert _rows(db.memory_jobs) == [] and _rows(db.memory_job_attempts) == [] and _rows(db.memory_budget_days) == []
    assert s.status()["queue"]["pending"] == 0
    assert s.status()["tiers"] == {"temporal": True, "core": True, "capture": True, "curator": False, "extraction": False}


# ── 정상 경로 · 원장 ─────────────────────────────────────────────────
def test_a_write_commits_first_then_embeds_and_leaves_a_ledger_without_any_text(memdb, vectors, clock):
    secret = "The private codeword is PURPLE-HERON."
    s = _store(clock, HashEmbedder())
    saved = _w(s, secret)
    job = _job(saved["id"])
    assert job.state == jobs.DONE and job.error_code is None and job.attempts == 1
    attempt = _attempts(job.job_id)[0]
    assert attempt.status == "ok" and attempt.model == "test-hash-64" and attempt.cost_micros == 0 and attempt.usage_kind == "none"
    inputs = [r for r in _rows(db.memory_job_inputs) if r.job_id == job.job_id]
    assert [(i.memory_id, i.role, i.ordinal) for i in inputs] == [(saved["id"], "document", 0)]
    assert inputs[0].revision_id == s.read(HUMAN, saved["id"])["revision_id"]
    for table in (db.memory_jobs, db.memory_job_attempts, db.memory_job_inputs):
        for row in _rows(table):
            assert secret not in repr(tuple(row))
    assert [r.memory_id for r in _vectors()] == [saved["id"]]
    assert s.search(HUMAN, SearchQuery(query="codeword heron", mode="semantic"))["results"][0]["id"] == saved["id"]


def test_the_ledger_is_committed_before_the_endpoint_is_called(memdb, vectors, clock):
    """호출 시점에 다른 연결에서 원장이 보여야 한다 — 응답이 없어도 무엇을 보냈는지 남는다."""
    seen = {}

    class Spy(HashEmbedder):
        def embed(self, texts):
            with memory_database.engine().connect() as c:
                seen["attempts"] = c.execute(sa.select(db.memory_job_attempts)).all()
                seen["inputs"] = c.execute(sa.select(db.memory_job_inputs)).all()
            return super().embed(texts)

    s = _store(clock, Spy())
    saved = _w(s, "Ledger before the call.")
    assert [a.status for a in seen["attempts"]] == ["intent"]
    assert [i.memory_id for i in seen["inputs"]] == [saved["id"]]


def test_no_ledger_means_no_call(memdb, vectors, clock, monkeypatch):
    """원장 · 예약 커밋이 실패하면 호출도 없다(PRD §5.2). 원문은 이미 커밋됐다."""
    embedder = HashEmbedder()
    s = _store(clock, embedder)

    def broken(*_a, **_k):
        raise RuntimeError("ledger is broken")

    monkeypatch.setattr(jobs, "_quote", broken)
    saved = _w(s, "The ledger cannot be written.")
    assert embedder.calls == 0
    assert s.read(HUMAN, saved["id"])["body"] == "The ledger cannot be written."
    assert _job(saved["id"]).state == jobs.QUEUED and _rows(db.memory_job_attempts) == []


# ── 실패의 뜻 ────────────────────────────────────────────────────────
def test_a_provider_failure_never_becomes_done(memdb, vectors, clock):
    """제공자 실패가 "끝남, 자료 없음" 이 되지 못한다 — 시도는 error, 작업은 다시 줄을 서고, 벡터는 없다."""
    saved = _w(_store(clock, Down()), "The endpoint is down right now.")
    job = _job(saved["id"])
    assert job.state == jobs.QUEUED and job.error_code == "endpoint" and job.attempts == 1 and job.finished_at is None
    attempt = _attempts(job.job_id)[0]
    assert attempt.status == "error" and attempt.error_code == "endpoint"
    assert _vectors() == []
    assert _store(clock, Down()).backfill()["embedded"] == 0                      # 재시도는 곧이지만 바로는 아니다


def test_retries_are_bounded_then_a_failed_job_gets_a_later_chance(memdb, vectors, clock):
    down = Down()
    s = _store(clock, down)
    saved = _w(s, "Down for a while.")
    assert down.calls == 1
    clock.advance(seconds=31)
    s.backfill()
    job = _job(saved["id"])
    assert down.calls == 2 and job.state == jobs.FAILED and job.attempts == jobs.MAX_ATTEMPTS and job.finished_at is not None
    s.backfill()
    assert down.calls == 2                                                       # 쉬지 않고 부르지 않는다
    clock.advance(minutes=11)
    assert _store(clock, HashEmbedder()).backfill()["embedded"] == 1             # 끝점이 돌아오면 채워진다
    assert _job(saved["id"]).state == jobs.DONE and len(_vectors()) == 1


@pytest.mark.parametrize("answer", [[], [[0.1, 0.2], [0.3, 0.4]]], ids=["none", "too-many"])
def test_the_wrong_number_of_vectors_is_a_failure(memdb, vectors, clock, answer):
    class Wrong(HashEmbedder):
        def embed(self, texts):
            return answer

    saved = _w(_store(clock, Wrong()), "The endpoint miscounts.")
    assert _job(saved["id"]).state == jobs.QUEUED and _job(saved["id"]).error_code == "wrong_count" and _vectors() == []


def test_an_unusable_vector_is_a_failure_not_a_stored_row(memdb, vectors, clock):
    class Nan(HashEmbedder):
        def embed(self, texts):
            return [[float("nan")] * 64 for _ in texts]

    saved = _w(_store(clock, Nan()), "The endpoint returns NaN.")
    job = _job(saved["id"])
    assert job.state == jobs.QUEUED and job.error_code == "invalid_vector" and _vectors() == []
    assert _attempts(job.job_id)[0].status == "error"


# ── lease ───────────────────────────────────────────────────────────
def test_a_lost_lease_drops_the_answer_and_keeps_the_cost_unknown(memdb, vectors, clock):
    """답이 왔어도 lease 를 잃었으면 쓰지 않는다(PRD §14 재확인에서 더한 규칙). 그 시도는 unknown 이다."""
    class Stolen(HashEmbedder):
        def embed(self, texts):
            with memory_database.begin() as c:
                c.execute(sa.update(db.memory_jobs).values(lease_owner="another-worker"))
            return super().embed(texts)

    saved = _w(_store(clock, Stolen()), "Someone else took this job.")
    job = _job(saved["id"])
    assert job.state == jobs.LEASED and job.lease_owner == "another-worker" and _vectors() == []
    attempt = _attempts(job.job_id)[0]
    assert attempt.status == "unknown" and attempt.error_code == "lease_lost" and attempt.usage_kind == "unknown"


def test_a_worker_that_died_leaves_an_unknown_attempt_and_the_job_is_taken_again(memdb, vectors, clock):
    s = _store(clock, Down())
    saved = _w(s, "The worker will die.")
    clock.advance(seconds=31)
    with memory_database.begin() as c:
        c.execute(sa.update(db.memory_jobs).values(state=jobs.LEASED, lease_owner="dead", lease_until=clock() - timedelta(seconds=1), attempts=1))
        c.execute(sa.update(db.memory_job_attempts).values(status="intent"))
    healthy = _store(clock, HashEmbedder())
    assert healthy.backfill()["embedded"] == 1
    job = _job(saved["id"])
    assert job.state == jobs.DONE and job.attempts == 2
    assert [a.status for a in _attempts(job.job_id)] == ["unknown", "ok"]


def test_two_workers_never_call_for_the_same_job(memdb, vectors, clock):
    """같은 작업을 둘이 맡지 못한다 — 맡은 뒤에는 lease 가 끝나기 전에 다시 나오지 않는다."""
    s = _store(clock, Down())
    saved = _w(s, "Only one worker at a time.")
    clock.advance(seconds=31)
    sel = _store(clock, HashEmbedder()).selection()
    first = jobs.claim(s, sel, owner="a", limit=8)
    second = jobs.claim(s, sel, owner="b", limit=8)
    assert [c.memory_id for c in first] == [saved["id"]] and second == []


# ── 원문이 바뀌면 ────────────────────────────────────────────────────
def test_a_late_vector_that_waited_for_the_entry_lock_sees_the_new_version(memdb, vectors, clock):
    """머리 행의 잠금을 기다린 `_publish` 는 잠금을 얻은 뒤의 판으로 잰다. 한 문장으로 읽으면 Read Committed 가 판 표를 다시 읽지 않아 닫힌 판의 벡터가 새 벡터를 덮는다."""
    engine = memory_database.engine()
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite 는 쓰기 트랜잭션이 하나라 잠금을 기다리는 문장이 없다")
    s = _store(clock, Down())
    saved = _w(s, "The version being embedded.")
    clock.advance(seconds=31)
    embedder = HashEmbedder()
    sel = _store(clock, embedder).selection()
    claims = jobs.claim(s, sel, owner="a", limit=8)
    assert [c.memory_id for c in claims] == [saved["id"]]
    out: dict = {}
    with engine.connect() as writer:
        replacing = writer.begin()                   # 교체가 머리 행을 쥐고 판을 닫았고 아직 커밋하지 않았다
        writer.execute(sa.select(db.memory_entries.c.id).where(db.memory_entries.c.id == saved["id"]).with_for_update())
        writer.execute(sa.update(db.memory_revisions).where(db.memory_revisions.c.memory_id == saved["id"]).values(invalidated_at=s.now()))
        worker = threading.Thread(target=lambda: out.update(jobs._publish(s, sel, owner="a", claims=claims, vectors=embedder.embed([c.body for c in claims]), error=None)))
        worker.start()
        with engine.connect() as probe:
            for _ in range(200):
                if probe.execute(sa.text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")).scalar():
                    break
                probe.rollback()
                threading.Event().wait(0.05)
        replacing.commit()
    worker.join(30)
    assert not worker.is_alive()
    assert out == {"embedded": 0, "failed": 0, "dropped": 0}
    job = _job(saved["id"])
    assert (job.state, job.error_code) == (jobs.CANCELLED, "source_changed") and _vectors() == []


def test_publish_and_forget_take_their_locks_in_the_same_order(memdb, vectors, clock):
    """`forget` 은 머리 → 작업 순서로 잠근다. `_publish` 가 거꾸로면 작업을 쥔 채 머리를 기다리고 `forget` 은 머리를 쥔 채 작업을 기다려, PostgreSQL 이 한쪽을 교착으로 끊는다(재시도 없음)."""
    engine = memory_database.engine()
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite 는 쓰기 트랜잭션이 하나라 잠금을 기다리는 문장이 없다")
    s = _store(clock, Down())
    saved = _w(s, "The memory being forgotten.")
    clock.advance(seconds=31)
    embedder = HashEmbedder()
    sel = _store(clock, embedder).selection()
    claims = jobs.claim(s, sel, owner="a", limit=8)
    assert [c.memory_id for c in claims] == [saved["id"]]
    out: dict = {}
    errors: list = []

    def publish():
        try:
            out.update(jobs._publish(s, sel, owner="a", claims=claims, vectors=embedder.embed([c.body for c in claims]), error=None))
        except Exception as exc:  # noqa: BLE001 — 교착이면 여기로 온다
            errors.append(exc)

    entries = db.memory_entries
    with engine.connect() as forgetting:
        tx = forgetting.begin()
        forgetting.execute(sa.select(entries.c.id).where(entries.c.id == saved["id"]).with_for_update())    # `forget` 의 첫 걸음
        worker = threading.Thread(target=publish)
        worker.start()
        with engine.connect() as probe:
            for _ in range(200):
                if probe.execute(sa.text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")).scalar():
                    break
                probe.rollback()
                threading.Event().wait(0.05)
        jobs.cancel_for(forgetting, saved["id"], now=s.now())                                               # 다음 걸음 — 옛 순서면 여기서 교착이다
        forgetting.execute(sa.delete(entries).where(entries.c.id == saved["id"]))
        tx.commit()
    worker.join(30)
    assert not worker.is_alive() and errors == []
    assert out == {"embedded": 0, "failed": 0, "dropped": 1} and _vectors() == []
    job = _job(saved["id"])
    assert (job.state, job.error_code) == (jobs.CANCELLED, "source_forgotten")


def test_a_batch_publishes_each_memory_in_its_own_transaction(memdb, vectors, clock, monkeypatch):
    """머리를 여럿 쥔 채 다음 머리를 기다리지 않는다 — 머리 여럿을 잠그는 쇠퇴와 순서가 갈리면 교착이다. 한 건이 실패해도 앞 건은 이미 커밋돼 있다."""
    s = _store(clock, Down())
    saved = [_w(s, f"Batch memory {name}.") for name in ("one", "two", "three")]
    clock.advance(seconds=31)
    embedder = HashEmbedder()
    sel = _store(clock, embedder).selection()
    claims = jobs.claim(s, sel, owner="a", limit=8)
    assert len(claims) == len(saved)
    opened = []
    real = jobs.memdb.writing

    def counting(engine):
        opened.append(engine)
        return real(engine)

    monkeypatch.setattr(jobs.memdb, "writing", counting)
    assert jobs._publish(s, sel, owner="a", claims=claims, vectors=embedder.embed([c.body for c in claims]), error=None)["embedded"] == 3
    assert len(opened) == 3 and len(_vectors()) == 3


def test_forgetting_during_the_call_does_not_bring_the_memory_back(memdb, vectors, clock):
    holder = {}

    class Forgetting(HashEmbedder):
        def embed(self, texts):
            with memory_database.begin() as c:
                jobs.cancel_for(c, holder["id"], now=clock())
                c.execute(sa.delete(db.memory_entries).where(db.memory_entries.c.id == holder["id"]))
            return super().embed(texts)

    s = _store(clock, None)
    holder["id"] = _w(s, "Forget this while it is being embedded.")["id"]
    assert _store(clock, Forgetting()).backfill()["embedded"] == 0
    assert _vectors() == []
    job = _job(holder["id"])
    assert job.state == jobs.CANCELLED and job.error_code == "source_forgotten"
    inputs = [r for r in _rows(db.memory_job_inputs) if r.job_id == job.job_id]
    assert [i.memory_id for i in inputs] == [holder["id"]]                        # 원장은 불투명한 id 로 남는다(본문 · 해시 없음)
    detail = s.job_detail(HUMAN, job.job_id)
    assert detail["attempts_detail"][0]["inputs"][0]["forgotten"] is True


def test_a_forgotten_memory_cancels_its_queued_job(memdb, vectors, clock):
    s = _store(clock, Down())
    saved = _w(s, "Queued, then forgotten.")
    s.forget(HUMAN, saved["id"])
    job = _job(saved["id"])
    assert job.state == jobs.CANCELLED and job.error_code == "source_forgotten"
    clock.advance(minutes=30)
    assert _store(clock, HashEmbedder()).backfill()["embedded"] == 0 and _vectors() == []


def test_a_retired_memory_is_not_sent(memdb, vectors, clock):
    s = _store(clock, Down())
    saved = _w(s, "Retired before the retry.")
    s.set_status(HUMAN, saved["id"], "retired")
    clock.advance(seconds=31)
    embedder = HashEmbedder()
    _store(clock, embedder).backfill()
    assert embedder.calls == 0 and _job(saved["id"]).error_code == "source_changed" and _vectors() == []


# ── 중복 · 지문 · 상한 ────────────────────────────────────────────────
def test_a_tags_only_change_is_not_embedded_again(memdb, vectors, clock):
    embedder = HashEmbedder()
    s = _store(clock, embedder)
    saved = _w(s, "Tags change but the text does not.")
    assert embedder.calls == 1
    assert _w(s, "Tags change but the text does not.", tags=["later"])["id"] == saved["id"]
    assert embedder.calls == 1 and len(_vectors()) == 1
    assert s.backfill()["embedded"] == 0 and embedder.calls == 1


def test_backfill_registers_each_revision_once_and_skips_shared_scopes(memdb, vectors, clock, monkeypatch):
    before = _store(clock)
    ids = [_w(before, f"An earlier fact number {n}.")["id"] for n in range(3)]
    embedder = HashEmbedder()
    s = _store(clock, embedder)
    assert s.status()["vectors_pending"] == 3
    done = s.backfill(limit=2)
    assert done["embedded"] == 2 and done["more"] is True
    assert s.backfill(limit=2)["embedded"] == 1
    assert s.backfill(limit=2) == {"embedded": 0, "more": False, "model": "test-hash-64"}
    assert s.status()["vectors_pending"] == 0
    assert len(_rows(db.memory_jobs)) == 3 and {r.memory_id for r in _vectors()} == set(ids)


def test_a_vector_from_another_endpoint_is_not_compared(memdb, vectors, clock):
    """같은 모델 이름이어도 끝점 · 전처리가 다르면 비교하지 않는다(PRD §5.1). 다시 채우면 지금 지문으로 바뀐다."""
    class Other(HashEmbedder):
        provider = "other-endpoint"

    s = _store(clock, HashEmbedder())
    saved = _w(s, "The release train leaves on Thursday.")
    other = _store(clock, Other())
    assert other.search(HUMAN, SearchQuery(query="release train", mode="semantic"))["results"] == []
    assert other.status()["vectors_pending"] == 1
    assert other.backfill()["embedded"] == 1
    assert other.search(HUMAN, SearchQuery(query="release train", mode="semantic"))["results"][0]["id"] == saved["id"]
    assert len(_vectors()) == 1                                                   # 항목 · 모델마다 한 줄이다


def test_changing_the_provider_closes_its_queue_and_going_back_fills_again(memdb, vectors, clock):
    """옛 제공자의 대기는 새 계정으로 옮기지 않는다(PRD §10). 되돌리면 벡터 없는 판을 다시 줄 세운다."""
    class Other(HashEmbedder):
        provider = "other-endpoint"

    s = _store(clock, Down())
    saved = _w(s, "Waiting for the first provider.")
    assert _job(saved["id"]).state == jobs.QUEUED
    other = _store(clock, Other())
    assert other.backfill()["embedded"] == 1
    rows = {r.fingerprint: r for r in _rows(db.memory_jobs)}
    assert sorted(r.state for r in rows.values()) == [jobs.CANCELLED, jobs.DONE]
    assert [r.error_code for r in rows.values() if r.state == jobs.CANCELLED] == ["provider_changed"]
    back = _store(clock, HashEmbedder())
    assert back.backfill()["embedded"] == 1
    assert [r.state for r in _rows(db.memory_jobs)] == [jobs.DONE, jobs.DONE]        # 되돌린 쪽의 닫힌 작업이 다시 돌았다


def test_a_lost_vector_is_filled_again_even_though_its_job_is_done(memdb, vectors, clock):
    s = _store(clock, HashEmbedder())
    saved = _w(s, "The vector table was rebuilt.")
    with memory_database.begin() as c:
        c.execute(sa.delete(db.memory_vectors))
    assert s.status()["vectors_pending"] == 1
    assert s.backfill()["embedded"] == 1
    assert _job(saved["id"]).state == jobs.DONE and len(_vectors()) == 1


def test_a_vector_of_an_older_body_is_not_compared(memdb, vectors, clock):
    s = _store(clock, HashEmbedder())
    saved = _w(s, "The deploy window is Thursday afternoon.")
    with memory_database.begin() as c:
        c.execute(sa.update(db.memory_vectors).values(body_hash="0" * 64))
    assert s.search(HUMAN, SearchQuery(query="deploy window", mode="semantic"))["results"] == []
    assert s.status()["vectors_pending"] == 1 and saved["id"]


def test_a_full_queue_still_saves_the_text(memdb, vectors, clock, monkeypatch):
    monkeypatch.setattr(jobs, "QUEUE_MAX", 1)
    monkeypatch.setattr(jobs, "BACKFILL_MAX", 1)
    down = Down()
    s = _store(clock, down)
    first = _w(s, "The first fact fills the queue.")
    second = _w(s, "The second fact finds it full.")
    assert s.read(HUMAN, second["id"])["body"] == "The second fact finds it full."
    assert [r.memory_id for r in _rows(db.memory_jobs)] == [first["id"]]
    monkeypatch.setattr(jobs, "QUEUE_MAX", 100)
    monkeypatch.setattr(jobs, "BACKFILL_MAX", 50)
    clock.advance(seconds=31)
    healthy = _store(clock, HashEmbedder())
    healthy.backfill()
    healthy.backfill()
    assert {r.memory_id for r in _vectors()} == {first["id"], second["id"]}       # 빈자리가 나면 채우기가 찾는다


# ── 돈이 나가는 끝점 ─────────────────────────────────────────────────
class Paid(HashEmbedder):
    """돈이 나가는 끝점처럼 보이는 임베딩 — 주소가 루프백이 아니다."""
    provider = "openai"


def _paid_store(clock, monkeypatch, embedder=None):
    embedder = embedder or Paid()
    selection = embeddings.Selection("openai", embedder.model, "https://embeddings.example.test/v1", embedder=embedder, api_key_env="X")
    s = _store(clock, embedder)
    monkeypatch.setattr(s, "selection", lambda: selection)
    return s, embedder


def _price(clock, s, usd=0.02, days=30):
    memory_settings.save({"prices": {embeddings.fingerprint(s.selection()): {
        "input_usd_per_mtok": usd, "source_url": "https://example.test/pricing", "checked_at": clock().isoformat(),
        "expires_at": (clock() + timedelta(days=days)).isoformat()}}})


def test_an_unknown_price_pauses_the_job_and_sends_nothing_then_resumes_by_itself(memdb, vectors, clock, monkeypatch):
    s, embedder = _paid_store(clock, monkeypatch)
    saved = _w(s, "The price is not known yet.")
    assert embedder.calls == 0
    job = _job(saved["id"])
    assert job.state == jobs.PAUSED and job.error_code == "price_unknown" and _rows(db.memory_job_attempts) == []
    assert s.status()["queue"]["paused"] == 1 and s.status()["queue"]["paused_reasons"] == ["price_unknown"]
    _price(clock, s)
    clock.advance(minutes=11)
    assert s.backfill()["embedded"] == 1 and embedder.calls == 1
    job = _job(saved["id"])
    assert job.state == jobs.DONE
    attempt = _attempts(job.job_id)[0]
    assert attempt.usage_kind == "estimate" and attempt.reserved_micros > 0 and attempt.cost_micros == attempt.reserved_micros


def test_an_expired_price_is_no_price(memdb, vectors, clock, monkeypatch):
    s, embedder = _paid_store(clock, monkeypatch)
    _price(clock, s, days=1)
    clock.advance(days=2)
    saved = _w(s, "The price has expired.")
    assert embedder.calls == 0 and _job(saved["id"]).error_code == "price_unknown"


def test_the_budgets_hold_the_job_and_the_text_is_still_saved(memdb, vectors, clock, monkeypatch):
    s, embedder = _paid_store(clock, monkeypatch)
    _price(clock, s, usd=1000.0)                                                  # 긴 글 하나가 작업 상한($0.01)을 넘는 단가
    saved = _w(s, "This one is over the job budget. " * 5)
    assert s.read(HUMAN, saved["id"])["body"]
    job = _job(saved["id"])
    assert job.state == jobs.PAUSED and job.error_code == "budget" and embedder.calls == 0
    assert s.status()["budget"] == {"reserved_usd": 0.0, "spent_usd": 0.0}


def test_retries_cannot_spend_past_the_reservation_and_a_silent_call_keeps_its_cost(memdb, vectors, clock, monkeypatch):
    class PaidDown(Paid):
        def embed(self, texts):
            self.calls += 1
            raise RuntimeError("no answer")

    s, _embedder = _paid_store(clock, monkeypatch, PaidDown())
    _price(clock, s)
    saved = _w(s, "No answer from the paid endpoint.")
    attempt = _attempts(_job(saved["id"]).job_id)[0]
    assert attempt.status == "error" and attempt.cost_micros is None and attempt.reserved_micros > 0
    with memory_database.engine().connect() as c:
        today = budget.today(c, clock())
    assert today["spent_usd"] == attempt.reserved_micros / budget.MICROS and today["reserved_usd"] == 0.0     # 답이 없던 호출은 0 으로 치지 않는다


class _Flaky(Paid):
    """첫 호출은 답이 없고 그다음은 답한다."""

    def embed(self, texts):
        if self.calls == 0:
            self.calls += 1
            raise RuntimeError("no answer")
        return super().embed(texts)


def _spent_today(clock):
    with memory_database.engine().connect() as c:
        return budget.today(c, clock())


def test_the_job_budget_counts_what_earlier_attempts_spent(memdb, vectors, clock, monkeypatch):
    """`abcd` · 단가 $1000/M · 작업 상한 $0.01 — 답이 없던 첫 시도가 $0.008 이면 재시도($0.004)를 보내지 않는다. 사람이 상한을 올리면 이어 간다. 종량 문은 그대로 닫혀 있다(시험의 공급자를 끼웠다)."""
    s, embedder = _paid_store(clock, monkeypatch, _Flaky())
    _price(clock, s, usd=1000.0)
    saved = _w(s, "abcd")
    job_id = _job(saved["id"]).job_id
    assert [(a.status, a.reserved_micros) for a in _attempts(job_id)] == [("error", 8000)]
    clock.advance(seconds=31)
    assert jobs.run_once(s, limit=8)["embedded"] == 0
    job = _job(saved["id"])
    assert (job.state, job.error_code) == (jobs.PAUSED, "budget") and embedder.calls == 1 and len(_attempts(job_id)) == 1
    assert _spent_today(clock) == {"reserved_usd": 0.0, "spent_usd": 0.008}        # 상한($0.01)을 넘지 않는다
    memory_settings.save({"budget": {"daily_usd": 1.0, "job_usd": 0.02}})
    clock.advance(minutes=11)
    assert jobs.run_once(s, limit=8)["embedded"] == 1
    assert _job(saved["id"]).state == jobs.DONE and _spent_today(clock)["spent_usd"] == 0.012


def test_a_retry_that_fits_the_job_budget_still_goes(memdb, vectors, clock, monkeypatch):
    s, embedder = _paid_store(clock, monkeypatch, _Flaky())
    _price(clock, s, usd=500.0)                                                    # $0.004 + $0.002 — 상한 안이다
    saved = _w(s, "abcd")
    clock.advance(seconds=31)
    assert jobs.run_once(s, limit=8)["embedded"] == 1
    assert _job(saved["id"]).state == jobs.DONE and embedder.calls >= 2 and _spent_today(clock)["spent_usd"] == 0.006


class _PaidDown(Paid):
    def embed(self, texts):
        self.calls += 1
        raise RuntimeError("no answer")


def _held_then_abandoned(clock, monkeypatch):
    """맡은 뒤 답을 쓰기 전에 사라진 작업자 — 예약이 묶인 채 남는다."""
    s, _embedder = _paid_store(clock, monkeypatch, _PaidDown())
    _price(clock, s)
    saved = _w(s, "The worker died holding this.")
    clock.advance(seconds=31)
    before = _spent_today(clock)["spent_usd"]
    claims = jobs.claim(s, s.selection(), owner="dead", limit=8)
    assert [c.memory_id for c in claims] == [saved["id"]]
    assert _spent_today(clock)["reserved_usd"] > 0
    return s, saved, claims[0], before


def test_forgetting_a_memory_whose_worker_died_does_not_keep_its_budget_held(memdb, vectors, clock, monkeypatch):
    """종량 문은 닫혀 있다 — 시험의 공급자를 끼웠다. 묶인 예약은 그날의 상한을 깎아 뒤의 호출을 막는다."""
    s, saved, claimed, before = _held_then_abandoned(clock, monkeypatch)
    s.forget(HUMAN, saved["id"])
    jobs.claim(s, s.selection(), owner="next", limit=8)
    assert _spent_today(clock)["reserved_usd"] > 0                                 # 기한 안이면 작업자가 아직 살아 있을 수 있다
    clock.advance(seconds=121)
    jobs.claim(s, s.selection(), owner="next", limit=8)
    today = _spent_today(clock)
    assert today["reserved_usd"] == 0.0 and today["spent_usd"] == before + claimed.reserved / budget.MICROS    # 보냈는지 모르니 푸는 대신 쓴 것으로 친다
    attempt = next(a for a in _attempts(claimed.job_id) if a.attempt_no == claimed.attempt_no)
    assert (attempt.status, attempt.error_code) == ("unknown", "lease_expired")


def test_a_provider_change_after_a_worker_died_does_not_keep_its_budget_held(memdb, vectors, clock, monkeypatch):
    s, _saved, claimed, before = _held_then_abandoned(clock, monkeypatch)
    clock.advance(seconds=121)
    with memory_database.begin() as c:
        jobs.register_missing(c, fingerprint="another-provider", model="m", now=s.now(), limit=8)
    assert next(r for r in _rows(db.memory_jobs) if r.job_id == claimed.job_id).state == jobs.CANCELLED
    jobs.claim(s, s.selection(), owner="next", limit=8)
    today = _spent_today(clock)
    assert today["reserved_usd"] == 0.0 and today["spent_usd"] == before + claimed.reserved / budget.MICROS


def test_a_late_worker_is_not_charged_twice_after_its_reservation_was_settled(memdb, vectors, clock, monkeypatch):
    s, saved, claimed, _before = _held_then_abandoned(clock, monkeypatch)
    s.forget(HUMAN, saved["id"])
    clock.advance(seconds=121)
    jobs.claim(s, s.selection(), owner="next", limit=8)
    settled = _spent_today(clock)
    embedder = HashEmbedder()
    out = jobs._publish(s, s.selection(), owner="dead", claims=[claimed], vectors=embedder.embed([claimed.body]), error=None)
    assert out["dropped"] == 1 and _spent_today(clock) == settled


@pytest.mark.parametrize("closed", [False, True], ids=["lease_expired", "job_cancelled"])
def test_a_late_answer_and_the_next_claim_never_wait_for_each_other(memdb, vectors, clock, monkeypatch, closed):
    """늦은 답이 정산까지 마치고 커밋 전인 때 다음 `claim` 이 돈다. 옛 순서(답: 예약 → 시도, 정산: 시도 → 예약)면 PostgreSQL 이 한쪽을 교착으로 끊어 답이나 회수가 사라진다. 종량 문은 닫혀 있다 — 시험의 공급자를 끼웠다."""
    if memory_database.engine().dialect.name != "postgresql":
        pytest.skip("SQLite 는 쓰기 트랜잭션이 하나라 잠금을 기다리는 문장이 없다")
    s, saved, claimed, before = _held_then_abandoned(clock, monkeypatch)
    if closed:
        s.forget(HUMAN, saved["id"])
    clock.advance(seconds=121)
    sel = s.selection()
    settled, resume = threading.Event(), threading.Event()
    real_settle = jobs.budget_book.settle
    errors: list = []
    answer: dict = {}
    late_worker = threading.current_thread

    def pausing_settle(c, reservation, *, cost, now):
        real_settle(c, reservation, cost=cost, now=now)
        if late_worker().name == "late-answer":
            settled.set()
            resume.wait(30)

    def run(work):
        try:
            work()
        except Exception as exc:  # noqa: BLE001 — 교착이면 여기로 온다
            errors.append(exc)

    monkeypatch.setattr(jobs.budget_book, "settle", pausing_settle)
    publishing = threading.Thread(name="late-answer", target=run, args=(
        lambda: answer.update(jobs._publish(s, sel, owner="dead", claims=[claimed], vectors=HashEmbedder().embed([claimed.body]), error=None)),))
    publishing.start()
    assert settled.wait(30)
    claiming = threading.Thread(target=run, args=(lambda: jobs.claim(s, sel, owner="next", limit=8),))
    claiming.start()
    claiming.join(10)
    assert not claiming.is_alive()                                                 # 답을 쓰는 작업자를 기다리지 않는다
    resume.set()
    publishing.join(30)
    assert not publishing.is_alive() and errors == []
    assert answer == ({"embedded": 0, "failed": 0, "dropped": 1} if closed else {"embedded": 1, "failed": 0, "dropped": 0})
    today = _spent_today(clock)
    assert today["reserved_usd"] == 0.0 and today["spent_usd"] == before + claimed.reserved / budget.MICROS     # 한 번만 쳤다


def test_a_late_answer_takes_the_attempt_before_the_reservation_on_every_path(memdb, vectors, clock, monkeypatch):
    """잠금 순서는 시도 → 예약이다 — 성공 경로만 거꾸로면 시도를 쥐고 예약을 기다리는 쪽과 교착이다. 두 방언에서 문장 순서로 잰다."""
    s, _saved, claimed, _before = _held_then_abandoned(clock, monkeypatch)
    sel = s.selection()
    seen: list[str] = []

    def note(_conn, _cursor, statement, _params, _context, _many):
        seen.append(statement)

    engine = s.engine()
    sa.event.listen(engine, "before_cursor_execute", note)
    try:
        out = jobs._publish(s, sel, owner="dead", claims=[claimed], vectors=HashEmbedder().embed([claimed.body]), error=None)
    finally:
        sa.event.remove(engine, "before_cursor_execute", note)
    assert out["embedded"] == 1

    def first(table):
        return next(i for i, statement in enumerate(seen) if table in statement)

    assert first("memory_entries") < first("memory_jobs") < first("memory_job_attempts") < first("memory_budget_reservations") < first("memory_budget_days")


def test_an_expired_lease_is_left_to_the_claim_that_holds_its_job(memdb, vectors, clock, monkeypatch):
    """lease 가 끝난 작업의 시도는 작업 행을 쥔 `claim` 이 닫는다 — 정산이 먼저 쥐면 다른 `claim` 의 하루 합계와 엇갈린다."""
    s, _saved, claimed, before = _held_then_abandoned(clock, monkeypatch)
    clock.advance(seconds=121)
    with memory_database.begin() as c:
        jobs._settle_abandoned(c, s.now())
    assert _spent_today(clock)["reserved_usd"] > 0
    jobs.claim(s, s.selection(), owner="next", limit=0)
    assert _spent_today(clock)["reserved_usd"] > 0                                 # 맡지 않았으면 그 작업은 아직 그대로다
    jobs.claim(s, s.selection(), owner="next", limit=8)
    attempt = next(a for a in _attempts(claimed.job_id) if a.attempt_no == claimed.attempt_no)
    assert (attempt.status, attempt.error_code) == ("unknown", "lease_expired")
    assert _spent_today(clock)["spent_usd"] >= before + claimed.reserved / budget.MICROS


HELD_AMOUNT = 1000


def _plant_held(s, clock, held):
    """예약이 묶인 작업을 곧바로 심는다 — `held` 는 job_id 순서의 (작업 상태, 예약 날짜)다. 실제 경로로는 작업 순서와 날짜를 고를 수 없다."""
    old = clock() - timedelta(days=3)
    fingerprint = embeddings.fingerprint(s.selection())
    with memory_database.begin() as c:
        for n, (state, day) in enumerate(held):
            job_id, reservation = f"job_{n:02d}", f"bud_{n:02d}"
            c.execute(sa.insert(db.memory_jobs).values(job_id=job_id, kind=jobs.EMBEDDING, dedupe_key=job_id, fingerprint=fingerprint, generation=0, state=state, attempts=1,
                                                       lease_owner="dead", lease_until=old, created_at=old, updated_at=old))
            c.execute(sa.insert(db.memory_budget_reservations).values(reservation_id=reservation, payer=budget.PAYER, day=day, job_id=job_id, amount_micros=HELD_AMOUNT,
                                                                      state=budget.HELD, created_at=old))
            c.execute(sa.insert(db.memory_job_attempts).values(job_id=job_id, attempt_no=1, generation=0, status="intent", started_at=old, reservation_id=reservation,
                                                               reserved_micros=HELD_AMOUNT))
        for day in {day for _state, day in held}:
            c.execute(sa.insert(db.memory_budget_days).values(payer=budget.PAYER, day=day, reserved_micros=HELD_AMOUNT * sum(d == day for _state, d in held), spent_micros=0,
                                                              updated_at=old))


def test_a_transaction_takes_the_day_totals_in_date_order(memdb, vectors, clock, monkeypatch):
    """닫힌 작업의 정산은 따로 커밋하고, `claim` 은 lease 가 끝난 시도를 날짜 순서로 닫은 뒤 오늘 몫을 잡는다 — 한 트랜잭션이 날짜를 거슬러 쥐면 다른 트랜잭션과 교착이다. 두 방언에서 쥐는 순서로 잰다. 종량 문은 닫혀 있다 — 시험의 공급자를 끼웠다."""
    s, _embedder = _paid_store(clock, monkeypatch, _PaidDown())
    _price(clock, s)
    saved = _w(s, "A fact waiting for its next try.")                              # 가장 새 작업이라 예전 순서면 오늘 몫을 먼저 잡는다
    clock.advance(seconds=31)
    today, yesterday, before = (budget.day_of(clock() - timedelta(days=n)) for n in range(3))
    _plant_held(s, clock, [(jobs.CANCELLED, yesterday), (jobs.CANCELLED, before), (jobs.LEASED, yesterday), (jobs.LEASED, before)])
    transactions: list = []
    real = budget._day_row

    def noted(c, payer, day, now):
        if not transactions or transactions[-1][0] is not c:
            transactions.append((c, []))
        transactions[-1][1].append(day)
        return real(c, payer, day, now)

    monkeypatch.setattr(budget, "_day_row", noted)
    taken = jobs.claim(s, s.selection(), owner="next", limit=8)
    assert [item.memory_id for item in taken] == [saved["id"]]
    assert [days for _c, days in transactions] == [[before, yesterday], [before, yesterday, today]]


@pytest.mark.parametrize("state", [jobs.CANCELLED, jobs.LEASED], ids=["abandoned", "lease_expired"])
def test_two_workers_settling_several_days_never_wait_for_each_other(memdb, vectors, clock, monkeypatch, state):
    """SKIP LOCKED 가 작업자 하나에 그제 · 어제를, 다른 하나에 어제 · 그제의 예약을 나눠 준 때다. 작업 순서로 정산하면 서로의 하루 합계를 기다려 PostgreSQL 이 한쪽을 끊는다. 종량 문은 닫혀 있다 — 시험의 공급자를 끼웠다."""
    if memory_database.engine().dialect.name != "postgresql":
        pytest.skip("SQLite 는 쓰기 트랜잭션이 하나라 잠금을 기다리는 문장이 없다")
    s, _embedder = _paid_store(clock, monkeypatch, _PaidDown())
    _price(clock, s)
    yesterday, before = (budget.day_of(clock() - timedelta(days=n)) for n in (1, 2))
    _plant_held(s, clock, [(state, before), (state, yesterday), (state, yesterday), (state, before)])
    settled, passed = threading.Event(), threading.local()
    barrier = threading.Barrier(2, timeout=3)
    real = jobs.budget_book.settle
    errors: list = []

    def pausing(c, reservation, *, cost, now):
        real(c, reservation, cost=cost, now=now)
        if not getattr(passed, "once", False):
            passed.once = True
            settled.set()
            try:
                barrier.wait()                                                     # 상대도 첫 정산을 마칠 때까지 — 예전 순서면 둘 다 하루 합계를 하나씩 쥔다
            except threading.BrokenBarrierError:
                pass                                                               # 상대가 내 하루 합계를 기다린다: 같은 순서다

    def work(name):
        try:
            jobs.claim(s, s.selection(), owner=name, limit=8)
        except Exception as exc:  # noqa: BLE001 — 교착이면 여기로 온다
            errors.append(exc)

    monkeypatch.setattr(jobs.budget_book, "settle", pausing)
    locked = db.memory_job_attempts if state == jobs.CANCELLED else db.memory_jobs   # 정산과 `claim` 이 SKIP LOCKED 로 집는 행
    holder = memory_database.engine().connect()
    try:
        transaction = holder.begin()
        holder.execute(sa.select(locked.c.job_id).where(locked.c.job_id.in_(["job_01", "job_03"])).with_for_update()).all()
        first = threading.Thread(target=work, args=("first",))
        first.start()
        assert settled.wait(30)
        transaction.rollback()
    finally:
        holder.close()
    second = threading.Thread(target=work, args=("second",))
    second.start()
    first.join(30)
    second.join(30)
    assert not first.is_alive() and not second.is_alive() and errors == []
    assert {r.day: (int(r.reserved_micros), int(r.spent_micros)) for r in _rows(db.memory_budget_days)} == {day: (0, 2 * HELD_AMOUNT) for day in (before, yesterday)}
    assert {r.state for r in _rows(db.memory_budget_reservations)} == {budget.UNKNOWN}


def test_a_live_worker_keeps_its_reservation_until_it_answers(memdb, vectors, clock, monkeypatch):
    s, _saved, _claimed, _before = _held_then_abandoned(clock, monkeypatch)
    held = _spent_today(clock)
    clock.advance(seconds=60)                                                      # 기한(120초) 안
    jobs.claim(s, s.selection(), owner="next", limit=8)
    assert _spent_today(clock) == held


def test_a_query_on_a_paid_endpoint_needs_a_price_and_falls_back_to_keywords(memdb, vectors, clock, monkeypatch):
    s, embedder = _paid_store(clock, monkeypatch)
    plain = _store(clock)
    _w(plain, "The deploy window is Thursday afternoon.")
    found = s.search(HUMAN, SearchQuery(query="deploy window", mode="hybrid"))
    assert embedder.calls == 0 and found["mode"] == "keyword" and len(found["results"]) == 1
    with pytest.raises(SemanticUnavailable):
        s.search(HUMAN, SearchQuery(query="deploy window", mode="semantic"))
    _price(clock, s)
    s.search(HUMAN, SearchQuery(query="deploy window", mode="hybrid"))
    assert embedder.calls == 1
    with memory_database.engine().connect() as c:
        assert budget.today(c, clock())["spent_usd"] > 0


# ── 예산 장부 ────────────────────────────────────────────────────────
def test_reservations_cannot_pass_the_caps_and_bulk_leaves_the_interactive_share(memdb, clock):
    now = clock()
    with memory_database.begin() as c:
        kept = budget.reserve(c, amount=budget.micros(0.90), now=now, daily_usd=1.0, job_usd=1.0)
        assert kept is not None
        assert budget.reserve(c, amount=1, now=now, daily_usd=1.0, job_usd=1.0) is None                 # 일괄은 끝 10% 를 못 쓴다
        assert budget.reserve(c, amount=budget.micros(0.10), now=now, daily_usd=1.0, job_usd=1.0, interactive=True) is not None
        assert budget.reserve(c, amount=1, now=now, daily_usd=1.0, job_usd=1.0, interactive=True) is None
        assert budget.reserve(c, amount=budget.micros(0.02), now=now, daily_usd=5.0, job_usd=0.01) is None  # 작업 상한
        budget.settle(c, kept, cost=budget.micros(0.10), now=now)
        budget.settle(c, kept, cost=budget.micros(0.10), now=now)                                       # 두 번 적용되지 않는다
        assert budget.today(c, now) == {"reserved_usd": 0.10, "spent_usd": 0.10}
    tomorrow = now + timedelta(days=1)
    with memory_database.begin() as c:
        assert budget.reserve(c, amount=budget.micros(0.5), now=tomorrow, daily_usd=1.0, job_usd=1.0) is not None


def test_parallel_reservations_do_not_pass_the_daily_cap(memdb, clock):
    """같은 하루 행을 여럿이 잡아도 상한을 넘지 않는다(PRD §12) — SQLite 는 BEGIN IMMEDIATE, PostgreSQL 은 행 잠금."""
    results: list = []
    barrier = threading.Barrier(6)

    def worker():
        barrier.wait()
        with memory_database.begin() as c:
            results.append(budget.reserve(c, amount=budget.micros(0.2), now=clock(), daily_usd=1.0, job_usd=1.0, interactive=True))

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert sum(1 for r in results if r) == 5 and len(results) == 6


# ── 읽기 ────────────────────────────────────────────────────────────
def test_only_the_owner_reads_the_ledger_and_it_can_answer_by_input_memory(memdb, vectors, clock):
    s = _store(clock, HashEmbedder())
    a = _w(s, "First fact for the ledger.")
    b = _w(s, "Second fact for the ledger.")
    assert {j["memory_id"] for j in s.jobs_listing(HUMAN)["jobs"]} == {a["id"], b["id"]}
    assert [j["memory_id"] for j in s.jobs_listing(HUMAN, input_memory_id=a["id"])["jobs"]] == [a["id"]]
    assert [j["memory_id"] for j in s.jobs_listing(HUMAN, state="done", limit=1)["jobs"]] in ([a["id"]], [b["id"]])
    with pytest.raises(MemoryDenied):
        s.jobs_listing(CLAUDE)
    with pytest.raises(MemoryDenied):
        s.job_detail(Caller(kind="member", owner_id="usr_x", access_role="editor"), "job_x")
    with pytest.raises(MemoryNotFound):
        s.job_detail(HUMAN, "job_missing")
    with pytest.raises(MemoryInvalid):
        s.jobs_listing(HUMAN, state="nope")
    detail = s.job_detail(HUMAN, s.jobs_listing(HUMAN, input_memory_id=a["id"])["jobs"][0]["id"])
    assert detail["attempts_detail"][0]["inputs"][0]["forgotten"] is False and detail["attempts_detail"][0]["status"] == "ok"
    assert "First fact" not in repr(detail)
