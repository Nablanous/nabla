"""`atomic_io` 를 안 지나던 런타임 쓰기 둘(2차 감사 V2-S-10) — 하네스 카탈로그 실측 기록과 API 기억 파일.

- `harness_catalog.record_headless`: 예전 카탈로그 전체 쓰기에 Windows 공유 위반 재시도가
  없었다 — 읽는 쪽(목록·스캔)이 여는 몇 밀리초에 PermissionError 로 실측 결과를 잃었다.
- `api_memory.append`: tmp 이름이 `<hex12>.json.tmp` 로 고정이라 같은 토큰의 두 턴이 겹치면 서로의 tmp 를 가로챘다.
  토큰 정규식의 `$` 는 끝 개행을 허용했다.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from backend import atomic_io, harness_catalog, storage
from backend.executor import api_memory


def test_the_catalog_write_goes_through_atomic_io(tmp_path, monkeypatch):
    p = tmp_path / "harnesses.json"
    p.write_text(json.dumps({"harnesses": [{"id": "h1", "name": "H1"}]}), encoding="utf-8")
    monkeypatch.setattr(harness_catalog, "catalog_path", lambda: p)
    monkeypatch.setenv("NABLA_ROOT", str(tmp_path))
    seen: list = []
    real = atomic_io.write_json
    monkeypatch.setattr(atomic_io, "write_json", lambda path, obj, **kw: seen.append(Path(path)) or real(path, obj, **kw))
    harness_catalog.record_headless("h1", ["h1", "-p", "{prompt}"], when="2026-09-25")
    assert seen == [tmp_path / "config" / "agent-state" / "headless" / "h1.json"]
    assert json.loads(p.read_bytes()) == {"harnesses": [{"id": "h1", "name": "H1"}]}
    raw = seen[0].read_bytes()
    assert b"\r\n" not in raw and raw.endswith(b"\n")
    assert json.loads(raw)["headless"] == ["h1", "-p", "{prompt}"]
    assert harness_catalog.get("h1")["measured"] is True
    assert not list(seen[0].parent.glob("*.tmp"))


@pytest.mark.parametrize("bad", ["api:0123456789ab\n", "api:0123456789ab\r\n", "api:0123456789abc", "api:XYZ"])  # gitleaks:allow - api:<16진 12자> 꼴과 한 글자 차이가 시험의 목적이다
def test_tokens_with_trailing_newlines_are_not_tokens(bad):
    assert not api_memory.is_token(bad)
    with pytest.raises(ValueError):
        api_memory.path_for(bad)


def test_concurrent_appends_to_one_token_do_not_steal_each_others_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "runs_dir", lambda: tmp_path / "runs")
    token = api_memory.new_token()
    errors: list = []
    start = threading.Barrier(4)

    def worker(n: int) -> None:
        start.wait()
        for i in range(25):
            try:
                api_memory.append(token, f"q{n}-{i}", f"a{n}-{i}")
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # 예전 증상 — 고정 tmp 를 다른 턴이 먼저 옮겨 가 `os.replace` 가 FileNotFoundError 로 죽었다. Windows 에서는 대상이
    # 바뀌는 순간 **읽는** 쪽이 PermissionError 를 볼 수 있다(호출자가 삼키는 OSError — 기억이 안 남는 것이지 답이 죽는 것이
    # 아니다). 여기서 재는 것은 tmp 가로채기가 없어졌는가다.
    assert not [e for e in errors if e.startswith("FileNotFoundError")], errors[:3]
    doc = json.loads(api_memory.path_for(token).read_text(encoding="utf-8"))
    assert doc["turns"] and all(set(t) >= {"user", "assistant"} for t in doc["turns"])
    assert not list(api_memory.root().glob("*.tmp"))
