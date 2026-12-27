"""대화 검색(ux12-traycer-extras) — `GET /api/chat/sessions?q=` 의 계약. 파일 모드(DB 모드는 `test_db_chat_session_search.py`).

1. **쿼리가 없으면 지금의 목록 그대로**(바이트 동일) — 빈 `q` · 공백뿐인 `q`(공백 · 탭 · 줄바꿈)도 쿼리가 없는 것과 같다.
2. 제목 매치가 먼저, 본문 매치가 다음, 한 대화는 한 번만. 제목은 한 글자부터, 본문은 두 글자부터.
3. 대소문자 · 한글 · NFC/NFD 를 가리지 않는다. 검색어가 200자를 넘으면 400(영어 문구).
4. 발췌는 한 줄 · 약 80자이고 첫 매치를 품는다. 응답에는 대화 전문(`messages` · `history`)이 나가지 않는다 — 요약 + `match` 칸 하나.
5. 손상 문서(제목이 문자열이 아님 · `messages` 가 배열이 아님 · 항목의 `text` 가 문자열이 아님 · 깨진 파일)는 그 칸만 건너뛴다.
6. 결과는 최대 50개. 본문은 최근 `SESSIONS_KEEP` 개 문서에서만 찾는다(제목은 전부).
"""
from __future__ import annotations

import json
import os
import unicodedata

import pytest
from httpx import ASGITransport, AsyncClient

from backend import sessions, storage
from backend.main import create_app

from _paths import REPO_ROOT


@pytest.fixture
def app(tmp_path, monkeypatch):
    import shutil

    shutil.copytree(REPO_ROOT / "registry", tmp_path / "registry")
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    monkeypatch.setattr(storage, "structures_dir", lambda: tmp_path / "structures")
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "structures").mkdir(parents=True, exist_ok=True)
    return create_app()


async def _c(app):
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


_tick = iter(range(10_000))


def _save(sid, *, title=None, user="질문", answer="답변", extra=()):
    """세션 하나를 저장한다 — mtime 이 서로 달라 최신순이 뚜렷하다(저장 순서가 곧 오래된 순서)."""
    msgs = [{"role": "user", "text": user}, {"role": "assistant", "text": answer, "run_id": "r1"}]
    msgs += [{"role": "assistant", "text": t} for t in extra]
    doc = {"id": sid, "history": [[user, answer]], "messages": msgs, "model": {"id": "claude-code", "submodel": None}}
    if title is not None:
        doc["title"] = title
    sessions.save_doc(doc)
    path = sessions.sessions_dir() / f"{sid}.json"
    stamp = 1_800_000_000 + next(_tick)
    os.utime(path, (stamp, stamp))
    return sid


async def _get(app, q=None):
    async with await _c(app) as c:
        return await c.get("/api/chat/sessions", params=None if q is None else {"q": q})


def _ids(resp):
    return [s["id"] for s in resp.json()["sessions"]]


async def test_search_without_query_is_byte_identical(app):
    for i in range(3):
        _save(f"s{i}", title=f"title {i}")
    plain = await _get(app)
    assert plain.status_code == 200 and len(plain.json()["sessions"]) == 3
    for q in ("", "   ", "\t\n  \r\n"):                       # test_blank_or_spaces_query_is_no_query — 다듬은 뒤 비면 쿼리가 없는 것과 같다
        again = await _get(app, q)
        assert again.status_code == 200
        assert again.content == plain.content, repr(q)
    assert all("match" not in s for s in plain.json()["sessions"])


async def test_title_match_comes_before_body_match_and_each_chat_once(app):
    _save("body-only", title="Plan the migration", answer="we should retry the loop")
    _save("title-only", title="Fix the retry loop", answer="done")
    _save("both", title="Retry policy", answer="the retry policy is exponential")
    _save("neither", title="Weekly notes", answer="nothing relevant")
    resp = await _get(app, "retry")
    rows = resp.json()["sessions"]
    assert [r["id"] for r in rows] == ["both", "title-only", "body-only"]          # 제목 구역(최근순) → 본문 구역
    assert [r["match"]["in"] for r in rows] == ["title", "title", "body"]
    assert rows[2]["match"]["snippet"] and "retry" in rows[2]["match"]["snippet"].lower()
    assert len({r["id"] for r in rows}) == 3                                       # 한 대화는 한 번만


async def test_body_needs_two_characters_title_one(app):
    _save("t", title="rocket", answer="zzz")
    _save("b", title="plain", answer="a long text with rocket science")
    one = await _get(app, "r")
    assert _ids(one) == ["t"]                                                       # 한 글자는 제목만 — 본문의 r 은 보지 않는다
    assert _ids(await _get(app, "ro")) == ["t", "b"]


async def test_case_insensitive_and_korean(app):
    _save("ko", title="한글 제목 검토", answer="내용에 재시도 루프가 있다")
    _save("en", title="Mixed CASE Title", answer="x")
    assert _ids(await _get(app, "제목")) == ["ko"]
    assert _ids(await _get(app, "재시도")) == ["ko"]                                # 본문(두 글자)
    assert _ids(await _get(app, "mixed case")) == ["en"]
    assert _ids(await _get(app, "  MIXED   case  ")) == ["en"]                      # 앞뒤 공백 · 연속 공백 · 대문자


async def test_nfc_and_nfd_korean_match(app):
    nfd = unicodedata.normalize("NFD", "완성형과 조합형")
    _save("nfd", title=nfd, answer=unicodedata.normalize("NFD", "본문에 재시도 루프"))
    assert _ids(await _get(app, unicodedata.normalize("NFC", "완성형"))) == ["nfd"]
    assert _ids(await _get(app, unicodedata.normalize("NFD", "조합형"))) == ["nfd"]
    assert _ids(await _get(app, unicodedata.normalize("NFC", "재시도"))) == ["nfd"]


async def test_snippet_is_short_single_line_and_marks_the_hit_window(app):
    long_text = ("앞 " * 60) + "line one\nline  two   NEEDLE here\n\tline three" + (" 뒤" * 60)
    _save("long", title="unrelated", answer=long_text)
    row = (await _get(app, "needle")).json()["sessions"][0]
    snip = row["match"]["snippet"]
    assert row["match"]["in"] == "body"
    assert "\n" not in snip and "\t" not in snip and "  " not in snip
    assert "needle" in snip.lower()
    assert 20 < len(snip) <= 90, len(snip)
    assert snip.startswith("…") and snip.endswith("…")                              # 앞뒤가 잘렸다
    _save("short", title="unrelated two", answer="needle at the very start")
    short = [r for r in (await _get(app, "needle")).json()["sessions"] if r["id"] == "short"][0]["match"]["snippet"]
    assert short == "needle at the very start"                                       # 안 잘렸으면 … 없이 그대로


async def test_search_never_returns_messages_or_history(app):
    answer = "the retry answer " + "x" * (sessions.PREVIEW_CHARS * 2)
    _save("one", title="secret retry", answer=answer)
    rows = (await _get(app, "retry")).json()["sessions"]
    allowed = set(sessions.summary({"id": "x"}).keys()) | {"match"}
    for row in rows:
        assert set(row) <= allowed
        assert "messages" not in row and "history" not in row
    assert answer not in json.dumps(rows)                   # 전문은 안 나간다 - 본문은 목록 줄과 같은 미리보기 앞부분과 발췌뿐이다
    assert rows[0]["preview"] == answer[:sessions.PREVIEW_CHARS]


async def test_corrupt_session_file_is_skipped(app):
    _save("ok", title="needle title")
    d = sessions.sessions_dir()
    (d / "broken.json").write_text("{not json", encoding="utf-8")
    (d / "weird.json").write_text(json.dumps({"id": "weird", "title": 5, "messages": 7, "updated_at": "2026-01-01T00:00:00"}), encoding="utf-8")
    (d / "weird2.json").write_text(json.dumps({"id": "weird2", "title": ["x"], "messages": [None, {"text": 3}, {"text": ["needle"]}, "needle"]}),
                                   encoding="utf-8")
    resp = await _get(app, "needle")
    assert resp.status_code == 200
    assert _ids(resp) == ["ok"]                                  # 성한 것만 — 손상 칸은 조용히 건너뛴다
    assert (await _get(app, "zz")).status_code == 200


async def test_result_cap_is_50(app):
    for i in range(60):
        _save(f"cap{i:02d}", title=f"cap title {i}")
    rows = (await _get(app, "cap")).json()["sessions"]
    assert len(rows) == 50
    assert rows[0]["id"] == "cap59"                              # 최근순


async def test_query_over_200_characters_is_400(app):
    ok = await _get(app, "a" * 200)
    assert ok.status_code == 200
    too_long = await _get(app, "a" * 201)
    assert too_long.status_code == 400
    assert "Search text is too long (200 characters max)" in json.dumps(too_long.json())
    assert (await _get(app, " " * 500)).status_code == 200     # 공백뿐은 쿼리가 없는 것 — 길이 검사 전에 다듬는다


async def test_body_search_reads_only_the_latest_kept_sessions(app, monkeypatch):
    for sid, when in (("old", 0), ("mid", 1), ("new", 2)):
        _save(sid, title=f"{sid} title", answer="shared needle text")
    monkeypatch.setattr(sessions, "SESSIONS_KEEP", 2)           # 만든 뒤에 줄인다(저장이 프룬하지 않게)
    body = await _get(app, "needle")
    assert _ids(body) == ["new", "mid"]                          # 본문은 최근 2개만
    assert _ids(await _get(app, "title")) == ["new", "mid", "old"]   # 제목은 전부


def test_list_docs_limit_counts_sound_documents_only(app):
    _save("a", title="first")
    d = sessions.sessions_dir()
    (d / "zz-broken.json").write_text("{nope", encoding="utf-8")
    os.utime(d / "zz-broken.json", (2_000_000_000, 2_000_000_000))      # 가장 최신인 손상 파일
    _save("b", title="second")
    assert [x["id"] for x in sessions.list_docs(limit=2)] == ["b", "a"]  # 손상 파일은 세지 않고 건너뛴다
    assert len(sessions.list_docs()) == 2
    assert sessions.list_docs(limit=0) == []
