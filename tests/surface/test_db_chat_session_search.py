"""대화 검색의 DB 모드(ux12-traycer-extras) — 표를 자르지 않는 모드(D114)에서도 전문을 끝없이 읽지 않는다.

이름이 `test_db_` 로 시작해 `db` 마커가 붙고 CI 의 Postgres 잡도 이 파일을 모은다. 로컬은 tmp SQLite 이고 **실 `nabla` DB 를 가리키지 않는다**
(`tests/conftest.py` 가 URL 을 봉인하고 아래 fixture 가 자기 SQLite 를 심는다).

1. 파일 모드와 같은 결과 — 제목 먼저 · 본문 다음 · 한 대화는 한 번.
2. 제목은 요약(`list_summaries` — 트랜스크립트를 SQL 에서 뺀다)에서, 본문은 최근 `SESSIONS_KEEP` 개 문서에서만.
3. `db.list_sessions(limit=…)` 가 읽는 행 수 — `None` 은 지금과 같이 전부, 0 은 비어 있다.
4. 쿼리가 없는 응답은 지금의 목록 그대로.
"""
from __future__ import annotations

import json
import time

import pytest
from httpx import ASGITransport, AsyncClient

from backend import db, sessions, storage
from backend.main import create_app

from _paths import REPO_ROOT
from _optional import needs_index_workspace


@pytest.fixture
def root(tmp_path, monkeypatch):
    import shutil

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    return tmp_path


@pytest.fixture
def sqlite_url(root, monkeypatch):
    url = f"sqlite:///{(root / 'index.db').as_posix()}"
    monkeypatch.setenv(db.ENV_URL, url)
    db.reset()
    db.create_all()
    yield url
    db.reset()


def _save(sid, title, answer, when):
    """DB 모드의 write-through 로 저장하면서 `updated_at` 을 정해진 날로 박는다(표의 정렬 키) — 저장 때 벽시계를 읽지 않는다.

    예전에는 벽시계로 저장한 뒤 파일만 그 날로 다시 써서 동기화에 맡겼다. 두 쓰기가 같은 초 안이고 크기도 같으면 동기화가 바뀌지 않은
    파일로 보고 건너뛰어 DB 에 벽시계 시각이 남았다 — 이 파일만 따로 돌리면 대부분 빨강이었다(2026-10-05, 스무 번 중 열다섯)."""
    doc = {"id": sid, "title": title, "history": [["q", answer]],
           "messages": [{"role": "user", "text": "q"}, {"role": "assistant", "text": answer}]}
    stamp = f"2026-09-{10 + when:02d}T00:00:00"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sessions, "_now", lambda: stamp)
        saved = sessions.save_doc(doc)
    time.sleep(0.01)
    return saved


def _seed(n=3):
    for i in range(n):
        _save(f"s{i}", f"title {i}", "the shared needle text", i)
    db.sync_sessions()                     # write-through 가 이미 표에 적었다 — 동기화는 같은 것을 다시 읽을 뿐이다
    assert {d["id"] for d in db.list_sessions()} == {f"s{i}" for i in range(n)}


@needs_index_workspace
def test_db_search_matches_title_first_then_body_once(root, sqlite_url):
    _save("body", "Plan", "we should retry the loop", 0)
    _save("title", "Retry loop", "done", 1)
    _save("both", "Retry policy", "the retry policy", 2)
    _save("none", "Notes", "nothing", 3)
    db.sync_sessions()
    rows = sessions.search("retry")
    assert [r["id"] for r in rows] == ["both", "title", "body"]
    assert [r["match"]["in"] for r in rows] == ["title", "title", "body"]
    assert "retry" in rows[2]["match"]["snippet"].lower()
    assert all("messages" not in r and "history" not in r for r in rows)


@needs_index_workspace
def test_db_body_search_reads_only_the_latest_kept_sessions(root, sqlite_url, monkeypatch):
    _seed(3)
    monkeypatch.setattr(sessions, "SESSIONS_KEEP", 2)                     # DB 모드는 자르지 않는다 — 범위만 건다
    assert [r["id"] for r in sessions.search("needle")] == ["s2", "s1"]   # 본문은 최근 2개
    assert [r["id"] for r in sessions.search("title")] == ["s2", "s1", "s0"]   # 제목은 전부


@needs_index_workspace
def test_db_body_search_does_not_load_older_transcripts(root, sqlite_url, monkeypatch):
    """본문 범위 밖의 문서는 표에서 아예 읽지 않는다 — `list_sessions(limit)` 가 `LIMIT` 으로 읽은 행 수를 잰다."""
    _seed(5)
    monkeypatch.setattr(sessions, "SESSIONS_KEEP", 2)
    seen = []
    real = db.list_sessions
    monkeypatch.setattr(db, "list_sessions", lambda limit=None: (seen.append(limit), real(limit))[1])
    sessions.search("needle")
    assert seen == [2]                                                    # 본문 검색은 limit=SESSIONS_KEEP 로 한 번
    seen.clear()
    sessions.list_summaries()
    assert seen == []                                                     # 제목 쪽은 요약 길(`list_session_summaries`)이라 전문을 안 읽는다


@needs_index_workspace
def test_db_list_sessions_limit(root, sqlite_url):
    _seed(4)
    assert [d["id"] for d in db.list_sessions()] == ["s3", "s2", "s1", "s0"]
    assert [d["id"] for d in db.list_sessions(None)] == ["s3", "s2", "s1", "s0"]
    assert [d["id"] for d in db.list_sessions(2)] == ["s3", "s2"]
    assert db.list_sessions(0) == []
    assert [d["id"] for d in sessions.list_docs(limit=3)] == ["s3", "s2", "s1"]
    assert len(sessions.list_docs()) == 4


@needs_index_workspace
async def test_db_query_free_response_is_the_plain_list(root, sqlite_url):
    _seed(3)
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        plain = await c.get("/api/chat/sessions")
        blank = await c.get("/api/chat/sessions", params={"q": "   "})
        found = await c.get("/api/chat/sessions", params={"q": "needle"})
    assert plain.status_code == 200 and plain.content == blank.content
    assert [s["id"] for s in plain.json()["sessions"]] == ["s2", "s1", "s0"]
    assert [s["id"] for s in found.json()["sessions"]] == ["s2", "s1", "s0"]
    assert all(s["match"]["in"] == "body" for s in found.json()["sessions"])
    assert "match" not in json.dumps(plain.json())


@needs_index_workspace
async def test_db_response_says_when_older_chats_were_only_searched_by_title(root, sqlite_url, monkeypatch):
    _seed(3)
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        whole = await c.get("/api/chat/sessions", params={"q": "needle"})
        monkeypatch.setattr(sessions, "SESSIONS_KEEP", 2)
        cut = await c.get("/api/chat/sessions", params={"q": "needle"})
        title_only = await c.get("/api/chat/sessions", params={"q": "n"})      # 한 글자는 제목만이라 범위 말이 필요 없다
    assert "body_limit" not in whole.json()
    assert cut.json()["body_limit"] == 2 and [s["id"] for s in cut.json()["sessions"]] == ["s2", "s1"]
    assert "body_limit" not in title_only.json()
