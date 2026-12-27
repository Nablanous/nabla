"""codex rollout 글롭은 한 자리다 — 어댑터의 토큰 폴백과 PTY 리더가 같은 함수를 쓴다 (S9)."""
from __future__ import annotations

import json
import os
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

from backend import answer_source as asrc
from backend.executor.adapters import codex_cli


def test_codex_rollout_glob_is_shared_between_the_adapter_and_the_reader(tmp_path, monkeypatch):
    asked: list[tuple[Path, float]] = []

    def spy(home, since, *, born=False):
        asked.append((Path(home), since))
        return []

    monkeypatch.setattr(asrc, "rollouts_since", spy)
    assert codex_cli._rollout_tokens(tmp_path, 123.0) == ({}, None)
    assert codex_cli.descendant_usage(tmp_path, 124.0, "thread") == ({}, {})
    assert asrc.newest_rollout(tmp_path, 125.0) is None
    assert codex_cli._from_rollouts(tmp_path, 126.0, "thread", resumed=False) == (({}, None), ({}, {}))
    assert asked == [(tmp_path, 123.0), (tmp_path, 124.0), (tmp_path, 125.0), (tmp_path, 126.0)], "어댑터가 자기 글롭을 따로 들고 있으면 두 자리가 갈린다"


def test_newest_rollout_picks_the_latest_file_written_after_since(tmp_path):
    d = tmp_path / "sessions" / "2026" / "09" / "07"
    d.mkdir(parents=True)
    old = d / "rollout-old.jsonl"
    new = d / "rollout-new.jsonl"
    old.write_text("{}", encoding="utf-8")
    new.write_text("{}", encoding="utf-8")
    import os

    os.utime(old, (1_000_000, 1_000_000))
    assert asrc.newest_rollout(tmp_path, since=2_000_000) == new
    assert asrc.newest_rollout(tmp_path, since=new.stat().st_mtime + 10) is None
    assert asrc.newest_rollout(tmp_path / "nowhere", since=0) is None


def _log(home: Path, day: date, name: str, *, at: float, tokens: int = 0, root: str = "") -> Path:
    path = home / "sessions" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}" / f"rollout-{day}T10-00-00-{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"type": "session_meta", "payload": {"id": name, "session_id": root or name}}]
    if tokens:
        rows.append({"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": tokens, "output_tokens": 1, "total_tokens": tokens + 1}},
                                                      "rate_limits": {"primary": {"used_percent": 5.0}}}})
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    os.utime(path, (at, at))
    return path


def test_a_new_conversation_is_found_without_walking_the_whole_history(tmp_path, monkeypatch):
    """조각 수천이 한 홈을 나눠 쓴다(D853) - 호출이 끝날 때마다 지난 기록을 다 훑으면 조각 수의 제곱이다."""
    now, today = time.time(), date.today()
    for back in range(3, 40):
        _log(tmp_path, today - timedelta(days=back), f"old-{back}", at=now - back * 86400)
    mine = _log(tmp_path, today, "mine", at=now)
    looked = []
    scan = os.scandir
    with monkeypatch.context() as watched:           # 시험 폴더를 치우는 pytest 도 `os.scandir` 를 쓴다(Linux 는 숫자를 준다)
        watched.setattr(asrc.os, "scandir", lambda path: looked.append(Path(path)) or scan(path))
        watched.setattr(Path, "glob", lambda *_a, **_k: pytest.fail("the whole history was walked"))
        assert asrc.rollouts_since(tmp_path, now - 5, born=True) == [mine]
    assert len(looked) <= 4, looked


def test_a_resumed_conversation_is_found_in_the_day_it_began(tmp_path):
    now = time.time()
    old = _log(tmp_path, date.today() - timedelta(days=30), "resumed", at=now)
    assert asrc.rollouts_since(tmp_path, now - 5) == [old]
    assert asrc.rollouts_since(tmp_path, now - 5, born=True) == [old]            # 폴더 모양이 다른 판 - 그날의 폴더에 없으면 전체를 본다


def test_a_call_counts_its_own_tokens_and_not_those_of_a_neighbour_in_the_same_home(tmp_path):
    now, today = time.time(), date.today()
    _log(tmp_path, today, "mine", at=now - 1, tokens=10)
    _log(tmp_path, today, "neighbour", at=now, tokens=9999)                      # 더 새것이다
    _log(tmp_path, today, "child", at=now, tokens=7, root="mine")
    (tokens, limits), (kids, family) = codex_cli._from_rollouts(tmp_path, now - 5, "mine", resumed=False)
    assert tokens["total"] == 11 and limits is not None
    assert kids["total"] == 8 and family["spawned"] == 1
    (tokens, limits), (kids, family) = codex_cli._from_rollouts(tmp_path, now - 5, "never-written", resumed=False)
    assert tokens == {} and limits is not None and family == {}                   # 제 기록이 없으면 남의 토큰을 세지 않는다. 한도는 계정의 것이다
