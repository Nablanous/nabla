"""기억 저장소의 지연 측정(D175) — `python -m backend.memory.bench`(기본 저장소 SQLite) 또는 `--url <postgresql+psycopg://…/이름_test>`
(Team 등급의 PostgreSQL).

1k · 10k 항목에서 쓰기(중복 검사 · 임베딩 줄 포함)와 읽기(키워드 · 의미 · 혼합 · 거른 질의 · 세션 꾸러미)의 p50 · p95 를 잰다. 결과는
마크다운 표와 JSON 이다. SQLite 는 임시 데이터 뿌리에 새 파일을 만들어 잰다.

⚠️ **임베딩은 합성이다** — 낱말을 해시로 접은 결정론 벡터(`SyntheticEmbedder`)라 임베딩 API 의 지연은 들어 있지 않다. 재는 것은
저장소의 몫이다 — PostgreSQL 은 전문 검색 식 색인 · pgvector 의 KNN · 거르기 · 권고 잠금과 중복 검사, SQLite 는 FTS5 · 프로세스 안 코사인
(색인 없음 — 범위의 벡터 수에 비례한다) · `BEGIN IMMEDIATE` 와 중복 검사. 제공자를 켜면 그 끝점의 지연이 쓰기와 의미 검색에 더해진다.
PostgreSQL 은 대상 DB 의 기억 표를 비우므로 이름이 `_test` 나 `_bench` 로 끝나는 DB 만 받는다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

WORDS = ("deploy window release staging production database migration schema index query cache latency budget "
         "invoice customer contract renewal meeting agenda roadmap milestone sprint backlog ticket incident outage "
         "rollback hotfix branch merge review approval token secret vault policy audit report metric dashboard alert "
         "pipeline runner build test coverage lint format typing parser compiler runtime memory thread process queue "
         "worker scheduler cron backup restore snapshot region cluster node pod container image registry network proxy "
         "gateway route endpoint payload header cookie session login account billing pricing discount coupon campaign "
         "influencer channel audience retention churn funnel landing signup onboarding tutorial docs guide faq support "
         "rocket nozzle thrust chamber injector propellant oxidizer turbopump igniter valve sensor telemetry firmware").split()
TAGS = [f"tag{i:02d}" for i in range(20)]
AGENTS = ["claude", "codex", "kimi", "hermes"]
TASKS = [f"run:bench{i:02d}" for i in range(20)]


class SyntheticEmbedder:
    """낱말 주머니를 해시로 접은 단위 벡터 — 벤치 전용. 의미를 재지 않고 같은 낱말이 많을수록 가깝다."""

    def __init__(self, dim: int):
        self.dim = dim
        self.model = f"synthetic-hash-{dim}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * self.dim
            for w in t.lower().split():
                h = int.from_bytes(hashlib.blake2b(w.encode(), digest_size=8).digest(), "big")
                v[h % self.dim] += 1.0 if (h >> 32) & 1 else -1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


def _pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    k = (len(ordered) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def _timed(fn: Callable[[], Any]) -> float:
    t0 = time.perf_counter()
    fn()
    return (time.perf_counter() - t0) * 1000.0


def _sentence(rng: random.Random, i: int) -> str:
    words = rng.sample(WORDS, rng.randint(10, 18))
    return f"{' '.join(words).capitalize()} item {i}."


def run(url: str | None, sizes: list[int], queries: int, dim: int, seed: int = 7) -> dict[str, Any]:
    """`url` 이 PostgreSQL 이면 그 DB, None 이면 데이터 뿌리(`NABLA_ROOT`)의 SQLite 파일."""
    os.environ["NABLA_DATABASE_URL"] = url or ""
    from backend import db
    from backend.memory import database as memory_database
    from backend.memory.models import Caller, SearchQuery, WriteRequest
    from backend.memory.store import MemoryStore

    db.reset()
    memory_database.reset()
    if url:
        db.upgrade()
    import sqlalchemy as sa

    with memory_database.begin() as c:
        c.execute(sa.text("DELETE FROM memory_entries"))
        # 의미 검색을 재는 도구라 제공자 설정(기본 none)과 상관없이 벡터 표를 청한다 — Postgres 에 pgvector 가 없으면 키워드만 잰다
        db.ensure_memory_vectors(c, enabled=True)
        vectors = sa.inspect(c).has_table("memory_vectors")
        backend = c.dialect.name
        if backend == "postgresql":
            version = c.execute(sa.text("SELECT version()")).scalar()
            ext = c.execute(sa.text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar()
        else:
            version = "SQLite " + str(c.execute(sa.text("SELECT sqlite_version()")).scalar())
            ext = None
    rng = random.Random(seed)
    t0 = datetime(2026, 7, 1, tzinfo=timezone.utc)
    clock = {"at": t0}
    embedder = SyntheticEmbedder(dim) if vectors else None
    store = MemoryStore(clock=lambda: clock["at"], embedder=embedder, decay_every=0)
    human = Caller()
    agents = {a: Caller(kind="agent", agent_id=a, task_ids=frozenset(TASKS), session_id=f"bench/{a}") for a in AGENTS}
    out: dict[str, Any] = {"backend": backend, "server": version, "pgvector": ext, "dim": dim if vectors else None,
                           "embedder": embedder.model if embedder else None, "queries": queries, "sizes": {}}
    written = 0
    window = 200
    for size in sizes:
        writes: list[float] = []
        while written < size:
            agent = AGENTS[written % len(AGENTS)]
            caller = agents[agent] if written % 3 else human
            scope = "task" if written % 10 < 3 else "personal"
            req = WriteRequest(scope=scope, body=_sentence(rng, written), tags=rng.sample(TAGS, rng.randint(0, 2)),
                               importance=round(rng.random(), 2), task_id=rng.choice(TASKS) if scope == "task" else None)
            clock["at"] = t0 + timedelta(minutes=13 * written)
            ms = _timed(lambda: store.write(caller, req))
            if written >= size - window:
                writes.append(ms)
            written += 1
        with memory_database.begin() as c:                      # 대량으로 넣은 뒤의 통계 — 실제 설치는 autovacuum(SQLite 는 sqlite_stat1)이 같은 일을 한다
            c.execute(sa.text("ANALYZE memory_entries"))
            c.execute(sa.text("ANALYZE memory_sources"))
            if vectors:
                c.execute(sa.text("ANALYZE memory_vectors"))
        since = t0 + timedelta(minutes=13 * written * 2 // 3)
        qtexts = [" ".join(rng.sample(WORDS, 2)) for _ in range(queries)]
        cases: dict[str, Callable[[str], Any]] = {
            "keyword": lambda q: store.search(human, SearchQuery(query=q, mode="keyword", limit=10)),
            "keyword + filters (scope, tag, since)": lambda q: store.search(human, SearchQuery(
                query=q, mode="keyword", scopes=["task"], tags=[rng.choice(TAGS)], since=since, limit=10)),
            "recent + filters (agent, task)": lambda q: store.search(human, SearchQuery(
                query="", agent=rng.choice(AGENTS), task_id=rng.choice(TASKS), limit=10)),
        }
        if embedder:
            cases.update({
                "semantic": lambda q: store.search(human, SearchQuery(query=q, mode="semantic", limit=10)),
                "semantic + filters (scope, agent)": lambda q: store.search(human, SearchQuery(
                    query=q, mode="semantic", scopes=["personal"], agent=rng.choice(AGENTS), limit=10)),
                "hybrid": lambda q: store.search(human, SearchQuery(query=q, mode="hybrid", limit=10)),
            })
        cases["session pack (agent, 12 items)"] = lambda q: store.pack(agents["codex"], query=q)
        row: dict[str, Any] = {"write": {"p50": _pct(writes, 50), "p95": _pct(writes, 95), "n": len(writes)}}
        for name, fn in cases.items():
            for q in qtexts[:10]:
                fn(q)                                          # 데우기 — 계획 캐시 · 연결 풀
            times = [_timed(lambda q=q: fn(q)) for q in qtexts]
            row[name] = {"p50": _pct(times, 50), "p95": _pct(times, 95), "n": len(times)}
        out["sizes"][str(size)] = row
        print(f"[bench] {size} memories done", file=sys.stderr)
    return out


def table(res: dict[str, Any]) -> str:
    sizes = list(res["sizes"])
    names = list(res["sizes"][sizes[0]])
    head = "| operation | " + " | ".join(f"{s} p50 ms | {s} p95 ms" for s in sizes) + " |"
    sep = "|---|" + "---|---|" * len(sizes)
    lines = [head, sep]
    for name in names:
        cells = []
        for s in sizes:
            v = res["sizes"][s][name]
            cells += [f"{v['p50']:.1f}", f"{v['p95']:.1f}"]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m backend.memory.bench", description="Memory store latency benchmark")
    p.add_argument("--url", help="PostgreSQL URL of a disposable database whose name ends in _test or _bench "
                                 "(omit it to measure the default SQLite store in a temporary folder)")
    p.add_argument("--sizes", default="1000,10000", help="comma-separated memory counts (default %(default)s)")
    p.add_argument("--queries", type=int, default=200, help="queries per operation (default %(default)s)")
    p.add_argument("--dim", type=int, default=768, help="synthetic embedding size (default %(default)s)")
    p.add_argument("--json", metavar="PATH", help="also write the raw results here")
    args = p.parse_args(argv)
    name = (args.url or "").split("?", 1)[0].rsplit("/", 1)[-1]
    if args.url and not name.endswith(("_test", "_bench")):
        print("refusing: the database name must end in _test or _bench (the benchmark empties the memory tables)",
              file=sys.stderr)
        return 2
    # 감사 기록이 레포 · 실제 데이터 뿌리에 쌓이지 않게 벤치용 빈 뿌리를 쓴다
    os.environ["NABLA_ROOT"] = tempfile.mkdtemp(prefix="nabla-memory-bench-")
    res = run(args.url, [int(s) for s in args.sizes.split(",") if s.strip()], args.queries, args.dim)
    if args.json:
        with open(args.json, "w", encoding="utf-8", newline="\n") as f:
            json.dump(res, f, indent=2)
    vectors = f"pgvector {res['pgvector']}" if res["pgvector"] else ("in-process cosine" if res["dim"] else "none")
    print(f"{res['server']}\nvectors: {vectors} · embeddings: {res['embedder']} "
          f"(synthetic — no embedding API time) · {res['queries']} queries per operation\n")
    print(table(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
